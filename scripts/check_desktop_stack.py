"""Exercise the installed desktop engine's dispatch paths without network access."""
import argparse
from importlib import import_module

from freefall.commands import Command, parse_line
from freefall.instant import match, messaging_app
from freefall.live import match_ax


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-stt", action="store_true")
    args = parser.parse_args()
    modules = [
        "freefall.live.gemini", "freefall.live.interactions", "freefall.providers.chatgpt",
        "freefall.live.resolve", "freefall.server.dispatch", "freefall.decide.local",
        "PIL.Image", "websockets",
    ]
    if args.local_stt:
        modules.extend(["numpy", "onnxruntime", "onnx_asr"])
    for module in modules:
        import_module(module)

    if match("Open Messages and send a message to Robin saying hello") is not None:
        raise RuntimeError("compound request was consumed by the single-action shortcut")
    if messaging_app("Open Messages and send a message to Robin saying hello") != "Messages":
        raise RuntimeError("compound request lost its explicitly named app")
    if not isinstance(parse_line('open "Messages"'), Command):
        raise RuntimeError("app-open command unavailable")
    controls = [
        dict(role="AXButton", title="Recipient", x=0, y=0, w=80, h=24),
        dict(role="AXTextField", title="Recipient", x=0, y=50, w=80, h=24),
    ]
    match_result = match_ax("recipient text field", controls)
    if not match_result or match_result[0] is not controls[1]:
        raise RuntimeError("recipient field resolution failed")
    print("Desktop engine imports, compound routing, open command and field lookup passed.")


if __name__ == "__main__":
    main()
