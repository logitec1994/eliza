import sys

from lisa.core.config import load_settings
from lisa.core.exceptions import ConfigurationError


def main() -> int:
    try:
        settings = load_settings(require_bot_token=False)
    except ConfigurationError as exc:
        print(f"[CONFIG ERROR] {exc}", file=sys.stderr)
        return 1

    print(
        f"Lisa config loaded successfully. "
        f"LLM endpoint: {settings.llm.base_url} (model={settings.llm.model})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())