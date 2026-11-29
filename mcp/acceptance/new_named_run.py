"""Compatibility entry point; the implementation ships in the installed package."""
from pawnshop_mcp.named_run import create, main, new_selection


if __name__ == "__main__":
    raise SystemExit(main())
