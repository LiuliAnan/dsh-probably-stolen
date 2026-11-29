"""Compatibility entry point; the implementation ships in the installed package."""
from pawnshop_mcp.water_workflow import main, run


if __name__ == "__main__":
    raise SystemExit(main())
