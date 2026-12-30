"""The one spelling of an agent's model and effort in Telegram messages."""

from __future__ import annotations


def format_model_label(
    model: object, effort: object = None, provider: object = None
) -> str | None:
    """Return ``model@effort`` without the provider, or ``None`` without a model.

    The effort is left off when the model's own name already ends with it.
    """
    if not isinstance(model, str) or not model:
        return None
    if isinstance(provider, str) and provider:
        # A nested name such as ``anthropic/claude-sonnet-4-5`` under OpenCode
        # starts with something other than its provider, so it stays whole.
        model = model.removeprefix(f"{provider}/") or model
    if not isinstance(effort, str) or not effort:
        return model
    if model.endswith((f"-{effort}", f"@{effort}")):
        return model
    return f"{model}@{effort}"
