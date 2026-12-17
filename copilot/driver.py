"""Pure-HTTP Copilot driver.

Speaks copilot.com's chat protocol (a SignalR WebSocket on substrate.office.com,
see :mod:`copilot.protocol`) directly over ``curl_cffi`` — no browser required.
This is the low-level engine; most callers should use
:class:`copilot.client.CopilotClient`. The browser (:mod:`copilot.browser`) is
only used to sign in and, as a fallback, to mint a fresh token.
"""

import base64
import time
import uuid
from http.cookiejar import CookieJar
from pathlib import Path
from select import select
from typing import Optional
from urllib.parse import quote, urlencode

from curl_cffi.const import CurlECode, CurlInfo
from curl_cffi.curl import CurlError
from curl_cffi.requests import CurlWsFlag, Session

from .models import AbstractProvider, Conversation, ImageType
from .protocol import (
    CHATHUB_URL, DEFAULT_TIER, HANDSHAKE, MSA_TENANT, PING, VARIANTS,
    TurnParser, chat_frame, encode, hub_params, metrics_frame, resolve_tone,
    split_records,
)

# curl_cffi's WebSocket.recv() loops on CURLE_AGAIN forever (select() then retry)
# and never returns on an idle socket, so we drive the fragment loop ourselves to
# honour a deadline. CURL_SOCKET_BAD is libcurl's "no active socket" sentinel.
_CURL_SOCKET_BAD = -1


class ClearanceRequired(RuntimeError):
    """copilot.com refused the turn pending a human-verification check.

    The chat backend accepts signed-in turns without one today; this is raised
    if it starts rejecting them with a challenge/captcha result, so callers get
    a clear error instead of a generic failure.
    """


class AuthExpired(RuntimeError):
    """The chat socket rejected the access token (expired or revoked)."""


class Copilot(AbstractProvider):
    label = "Microsoft Copilot"
    url = "https://copilot.com"
    working = True
    supports_stream = True
    default_model = "Copilot"
    needs_auth = True  # copilot.com only chats when signed in

    # -- image input ---------------------------------------------------------

    _MIME_EXT = {
        "image/png": "png", "image/jpeg": "jpg", "image/gif": "gif",
        "image/webp": "webp", "image/bmp": "bmp",
    }

    @classmethod
    def _sniff_mime(cls, data: bytes):
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return "image/png"
        if data[:3] == b"\xff\xd8\xff":
            return "image/jpeg"
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return "image/gif"
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return "image/webp"
        if data[:2] == b"BM":
            return "image/bmp"
        return "image/png"

    @classmethod
    def _normalize_image(cls, item, session=None) -> dict:
        """Coerce an image item (bytes / data URL / https URL / local path /
        {'data'|'url': ..., 'mime': ..., 'filename': ...}) to raw bytes+mime."""
        mime = None
        filename = None
        if isinstance(item, dict):
            mime = item.get("mime") or item.get("media_type") or item.get("content_type")
            filename = item.get("filename") or item.get("name")
            inner = item.get("data") or item.get("bytes") or item.get("url") or item.get("image_url")
            item = inner
        if isinstance(item, (bytes, bytearray)):
            data = bytes(item)
        elif isinstance(item, str) and item.startswith("data:"):
            header, _, encoded = item.partition(",")
            mime = mime or header[5:].split(";")[0] or None
            data = base64.b64decode(encoded)
        elif isinstance(item, str) and item.lower().startswith(("http://", "https://")):
            if session is None:
                raise ValueError("fetching an image URL needs an HTTP session")
            resp = session.get(item)
            if resp.status_code != 200:
                raise RuntimeError(f"image download failed: HTTP {resp.status_code}")
            data = resp.content
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip()
            mime = mime or (ctype if ctype.startswith("image/") else None)
            if not filename:
                filename = Path(item.split("?")[0]).name or None
        elif isinstance(item, str) and Path(item).is_file():
            data = Path(item).read_bytes()
            filename = filename or Path(item).name
        else:
            raise ValueError(f"unsupported image item: {type(item).__name__}")
        mime = mime or cls._sniff_mime(data)
        ext = cls._MIME_EXT.get(mime, "png")
        return {"data": data, "mime": mime, "filename": filename or f"image.{ext}", "ext": ext}

    @staticmethod
    def _upload_image(session, access_token, conversation_id, img: dict, tier: str) -> str:
        """Upload one image via the web client's UploadFile endpoint; return its docId."""
        payload = [
            ("scenario", "UploadImage"),
            ("conversationId", conversation_id),
            ("FileBase64", f"data:{img['mime']};base64,{base64.b64encode(img['data']).decode()}"),
            ("optionsSets", "cwcgptvsan"),
            ("optionsSets", "flux_v3_gptv_enable_upload_multi_image_in_turn_wo_ch"),
        ]
        resp = session.post(
            "https://substrate.office.com/m365Copilot/UploadFile",
            data=urlencode(payload),
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Scenario": hub_params(tier)["scenario"],
                "X-Variants": "feature.EnableImageSupportInUploadFile",
                "Origin": "https://copilot.com",
                "Referer": "https://copilot.com/chat",
            },
        )
        if resp.status_code != 200:
            raise RuntimeError(f"image upload failed: HTTP {resp.status_code}: {resp.text[:200]}")
        body = resp.json()
        doc_id = body.get("docId") or body.get("id")
        if not doc_id and isinstance(body.get("data"), dict):
            doc_id = body["data"].get("docId") or body["data"].get("id")
        if not doc_id:
            raise RuntimeError(f"image upload response has no docId: {str(body)[:200]}")
        return doc_id

    def create_completion(
            self,
            prompt: str,
            stream: bool = False,
            proxy: str = None,
            timeout: int = 900,
            image: ImageType = None,
            images: list = None,
            conversation: Optional[Conversation] = None,
            conversation_id: str = None,
            return_conversation: bool = False,
            access_token: str = None,
            oid: str = None,
            tenant: str = MSA_TENANT,
            tone: str = None,
            model: str = None,
            tier: str = DEFAULT_TIER,
            locale: str = "en-us",
            **kwargs
        ):
        """Stream a Copilot reply to ``prompt``.

        Opens the chat hub socket with the signed-in ``access_token`` (scope
        ``substrate.office.com/sydney``) for the account ``oid``, sends one
        ``chat`` invocation and yields reply text as it streams. ``prompt`` is
        sent as one user message (the protocol has no separate system/role
        channel).

        Conversation targeting (first match wins):
          * ``conversation`` — reuse an existing :class:`Conversation` object;
          * ``conversation_id`` — continue a conversation by its id string;
          * neither — start a fresh one (the client picks its id). With
            ``return_conversation`` the new :class:`Conversation` is yielded first.
        """
        image_items = []
        if image is not None:
            image_items.append(image)
        if images:
            image_items.extend(images)
        if conversation is not None:
            conversation_id = conversation.conversation_id
            access_token = access_token or conversation.access_token
        if not access_token or not oid:
            raise ValueError("A signed-in access_token and account oid are required "
                             "(see copilot.auth.load_auth).")
        effective_tone = tone or resolve_tone(model)

        start_of_session = conversation_id is None
        if start_of_session:
            conversation_id = str(uuid.uuid4())
            if return_conversation:
                yield Conversation(conversation_id, CookieJar(), access_token)

        request_id = str(uuid.uuid4())
        session_id = str(uuid.uuid4())
        query = {
            "chatsessionid": request_id,
            "XRoutingParameterSessionKey": oid,
            "clientrequestid": request_id,
            "X-SessionId": session_id,
            "ConversationId": conversation_id,
            "access_token": access_token,
            "variants": VARIANTS,
            **hub_params(tier),
        }
        websocket_url = (CHATHUB_URL.format(oid=oid, tenant=tenant) + "?"
                         + urlencode(query, quote_via=quote, safe=","))

        with Session(timeout=timeout, proxy=proxy, impersonate="chrome",
                     headers={"Origin": "https://copilot.com"}) as session:
            annotations = []
            for item in image_items:
                img = self._normalize_image(item, session)
                doc_id = self._upload_image(
                    session, access_token, conversation_id, img, tier)
                annotations.append({
                    "id": doc_id,
                    "messageAnnotationType": "ImageFile",
                    "messageAnnotationMetadata": {
                        "@type": "File",
                        "annotationType": "File",
                        "fileType": img["ext"],
                        "fileName": img["filename"],
                    },
                })
            try:
                wss = session.ws_connect(websocket_url)
            except CurlError as exc:
                if "401" in str(exc) or "403" in str(exc):
                    raise AuthExpired(f"Copilot rejected the access token: {exc}") from exc
                raise
            wss.send(HANDSHAKE, CurlWsFlag.TEXT)
            wss.send(PING, CurlWsFlag.TEXT)
            # The web client sends the Metrics record in the same WebSocket
            # payload as the chat invocation; the paid/premium routes need it
            # for the turn to start.
            wss.send(
                encode(chat_frame(
                    prompt, request_id, session_id, start_of_session,
                    tone=effective_tone, locale=locale,
                    message_annotations=annotations or None,
                )) + encode(metrics_frame()),
                CurlWsFlag.TEXT,
            )
            yield from self._read_stream(wss, timeout)

    def _read_stream(self, wss, timeout: int, idle_timeout: int = 90):
        """Consume hub records until the turn completes, yielding reply text.

        ``idle_timeout`` bounds how long we wait for the *next* frame, so a
        stalled socket raises instead of blocking for the full ``timeout``.
        """
        parser = TurnParser()
        buffer = ""
        last_record = None
        overall_deadline = time.time() + timeout
        while not parser.done:
            idle_deadline = time.time() + idle_timeout
            try:
                chunk = self._recv_frame(wss, min(overall_deadline, idle_deadline))
            except Exception:
                break  # socket closed/errored -> end of stream
            if chunk is None:  # deadline passed with no frame
                if time.time() >= overall_deadline:
                    raise TimeoutError(f"Copilot stream exceeded {timeout}s")
                raise TimeoutError(
                    f"Copilot chat socket went silent for {idle_timeout}s; "
                    f"last record was {last_record!r}."
                )
            buffer += chunk.decode("utf-8", "replace")
            *complete, buffer = buffer.split("\x1e")
            for record in split_records("\x1e".join(complete)):
                last_record = record
                for text in parser.feed(record):
                    yield text
                if parser.error:
                    self._raise_error(parser.error)

        if not parser.done and not parser.text:
            raise RuntimeError(f"Invalid response: {last_record}")

    @staticmethod
    def _raise_error(error) -> None:
        message = str(error)
        lowered = message.lower()
        if any(word in lowered for word in ("challenge", "captcha", "turnstile")):
            raise ClearanceRequired(f"Copilot asked for human verification: {message}")
        if any(word in lowered for word in ("unauthorized", "token", "authentication")):
            raise AuthExpired(f"Copilot rejected the access token: {message}")
        raise RuntimeError(f"Copilot error: {message}")

    @staticmethod
    def _recv_frame(wss, deadline: float):
        """Block for one complete WS frame, or return ``None`` past ``deadline``.

        Reassembles libcurl's fragments like ``curl_cffi``'s own ``recv()`` but
        breaks out of the ``CURLE_AGAIN`` wait once ``deadline`` (epoch seconds)
        is reached, so an idle socket can't hang us indefinitely. Non-AGAIN curl
        errors (e.g. a closed connection) propagate to the caller.
        """
        sock_fd = wss.curl.getinfo(CurlInfo.ACTIVESOCKET)
        if sock_fd == _CURL_SOCKET_BAD:
            raise ConnectionError("WebSocket has no active socket")
        chunks = []
        while True:
            try:
                chunk, frame = wss.recv_fragment()
                chunks.append(chunk)
                if frame.bytesleft == 0 and frame.flags & CurlWsFlag.CONT == 0:
                    return b"".join(chunks)
            except CurlError as e:
                if e.code != CurlECode.AGAIN:
                    raise
                remaining = deadline - time.time()
                if remaining <= 0:
                    return None
                select([sock_fd], [], [], min(0.5, remaining))
