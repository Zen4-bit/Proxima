"""Proxima Agent command line."""
import argparse
import sys


def _tools() -> int:
    from .mcp_server.app import build_server
    from .mcp_server.control import Control
    from .mcp_server.policy import CATEGORIES, PolicyStore

    _, kit = build_server(PolicyStore(), Control(connected=False))
    by_cat: dict[str, list[str]] = {}
    for name, meta in kit.registry.items():
        by_cat.setdefault(meta["category"], []).append(name)
    for cid, meta in CATEGORIES.items():
        names = by_cat.get(cid, [])
        print(f"{meta['label']} ({len(names)}): {', '.join(names)}")
    print(f"\n{len(kit.registry)} tools")
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="proxima-agent", description="Proxima agent tools for AI apps.")
    parser.add_argument("command", nargs="?", default="serve", choices=["serve", "tools"])
    args, rest = parser.parse_known_args(argv)
    if args.command == "tools":
        return _tools()
    from .mcp_server.serve import main as serve_main
    return serve_main(rest)


def _safe_main() -> None:
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    _safe_main()
