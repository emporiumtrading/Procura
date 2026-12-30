"""Single source for model selection and connection checks."""
DEFAULTS = {"google": "gemini-3.5-flash-lite", "anthropic": "claude-sonnet-4-6",
            "openai": "gpt-4.1-mini"}


def resolve_model(provider, selected):
    if not isinstance(provider, str) or provider not in DEFAULTS:
        raise ValueError("Unsupported model provider")
    if selected is not None and not isinstance(selected, str):
        raise ValueError("Invalid model setting")
    selected = (selected or "").strip()
    if not selected or selected in DEFAULTS.values() or selected in {
        "gemini-2.0-flash", "gemini-pro", "claude-3-5-sonnet-20241022",
        "claude-sonnet-4-20250514", "gpt-4o", "gpt-4o-mini",
    }:
        return DEFAULTS[provider]
    raise ValueError("Unqualified model. Select a supported model in settings.")
