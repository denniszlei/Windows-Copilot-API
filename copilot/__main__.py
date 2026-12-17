"""Command-line entry point.

    python -m copilot login        # interactive sign-in, persists the session
    python -m copilot ask "hi"     # one-shot completion via the pure-HTTP driver
"""

import sys


def main(argv) -> int:
    cmd = argv[0] if argv else "ask"
    if cmd == "login":
        # The browser is used only for interactive sign-in / token capture.
        from .browser import BrowserCopilot

        BrowserCopilot(headless=False).login()
        return 0
    if cmd == "ask":
        # Optional flags before the prompt: --model <id> (see
        # copilot.protocol.MODEL_TONES) and --tier premium|free|paid_consumer.
        args = list(argv[1:])
        model = None
        tier = "premium"
        rest = []
        i = 0
        while i < len(args):
            if args[i] == "--model" and i + 1 < len(args):
                model = args[i + 1]
                i += 2
            elif args[i] == "--tier" and i + 1 < len(args):
                tier = args[i + 1]
                i += 2
            else:
                rest.append(args[i])
                i += 1
        prompt = " ".join(rest) or "Hello!"
        from .client import CopilotClient

        stream_kwargs = {"model": model} if model else {}
        for chunk in CopilotClient(tier=tier).stream(prompt, **stream_kwargs):
            if isinstance(chunk, str):
                print(chunk, end="", flush=True)
        print()
        return 0
    print(f"Unknown command: {cmd!r}. Use 'login' or 'ask <prompt>'.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
