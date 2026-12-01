"""Ephemeral prompt budgeting; never modifies the caller's durable history."""

from copy import deepcopy
import json

DEFAULT_CONTEXT_LIMIT = 32768
MAX_CONTEXT_LIMIT = 32768


def response_token_reserve(context_limit: int) -> int:
    """Reserve generation tokens from the configured context window."""
    return min(2048, max(64, context_limit // 4))


def estimate_tokens(text: str) -> int:
    """One estimated token per UTF-8 byte: deliberately very conservative.

    This can substantially overestimate ordinary text and trim earlier than a
    real tokenizer would. Metadata remains estimated until Ollama returns both
    prompt_eval_count and eval_count; those actual counts replace this estimate.
    """
    return len(text.encode("utf-8"))


def estimate_messages(messages: list[dict]) -> int:
    # Template framing is model-specific; allow overhead per message and reply.
    total = 32
    for message in messages:
        bounded = {key: value for key, value in message.items() if key != "images"}
        total += 16 + estimate_tokens(json.dumps(bounded, ensure_ascii=False))
        # Vision tokenization is model-specific. Reserve conservatively without
        # counting base64 bytes as text tokens.
        total += 2048 * len(message.get("images") or [])
    return total


def estimate_request(messages: list[dict], tools: list[dict] | None = None) -> int:
    """Count message and native-tool schema bytes with shared request framing."""
    message_tokens = estimate_messages(messages)
    if tools is None:
        return message_tokens
    return message_tokens + 32 + estimate_tokens(json.dumps(tools, ensure_ascii=False, separators=(",", ":")))


def prepare_context_details(
    messages: list[dict],
    context_limit: int = DEFAULT_CONTEXT_LIMIT,
    *,
    atomic_indices: set[int] | None = None,
    protected_indices: set[int] | None = None,
    overhead_tokens: int = 0,
) -> tuple[list[dict], dict[str, int | bool], int, tuple[int, ...]]:
    """Return a bounded prompt, metadata, reserve, and original indices retained.

    User turns are atomic, including assistant tool calls and tool replies.
    Consecutive user-context/attachment messages form independently removable
    groups. After older turns go, the newest standalone user context immediately
    preceding the latest user retains the largest suffix that fits alongside the
    full question. Only then may the question itself be shortened from the front.
    System messages are retained in their original positions and never shortened.
    Indices in ``atomic_indices`` are removed whole instead of shortened. Indices
    in ``protected_indices`` remain complete; system messages are protected too.
    ``truncated_messages`` counts each removed or shortened message once.
    """
    atomic = atomic_indices or set()
    protected = set(protected_indices or ())
    if type(context_limit) is not int or not 256 <= context_limit <= MAX_CONTEXT_LIMIT:
        raise ValueError("context_limit must be an integer between 256 and 32768")
    if type(overhead_tokens) is not int or overhead_tokens < 0:
        raise ValueError("overhead_tokens must be a non-negative integer")
    reserve = response_token_reserve(context_limit)
    budget = context_limit - reserve - overhead_tokens
    copied = deepcopy(messages)
    if any(type(index) is not int or not 0 <= index < len(copied) for index in protected | atomic):
        raise ValueError("Message indices must refer to an input message")
    for message in copied:
        if message.get("role") not in {"system", "user", "assistant", "tool"}:
            raise ValueError("Unsupported message role")
        if not isinstance(message.get("content", ""), str):
            raise ValueError("Message content must be text")
    groups = []
    for index, message in enumerate(copied):
        if message["role"] == "system":
            protected.add(index)
            continue
        if message["role"] == "user" or not groups:
            groups.append([])
        groups[-1].append(index)
    latest_user = next((i for i in range(len(copied) - 1, -1, -1) if copied[i]["role"] == "user"), None)
    latest_group = next((i for i, group in enumerate(groups) if latest_user in group), None)
    attachment = None
    if latest_group is not None and latest_group > 0:
        previous = groups[latest_group - 1]
        if len(previous) == 1 and copied[previous[0]]["role"] == "user":
            attachment = previous[0]
    keep = set(range(len(copied)))
    affected = set()

    def selected():
        return [m for i, m in enumerate(copied) if i in keep]

    def shorten(index: int) -> bool:
        """Keep the longest suffix fitting the current selection, if possible."""
        if index in atomic or index in protected:
            return False
        original = copied[index].get("content", "")
        copied[index]["content"] = ""
        if estimate_messages(selected()) > budget:
            copied[index]["content"] = original
            return False
        low, high = 0, len(original)
        while low < high:
            middle = (low + high + 1) // 2
            copied[index]["content"] = original[-middle:]
            if estimate_messages(selected()) <= budget:
                low = middle
            else:
                high = middle - 1
        copied[index]["content"] = original[-low:] if low else ""
        if low != len(original):
            affected.add(index)
        return True

    for group in groups:
        if estimate_messages(selected()) <= budget:
            break
        if any(index in protected for index in group):
            continue
        if latest_user in group:
            break
        if attachment in group and shorten(attachment):
            break
        keep.difference_update(group)
        affected.update(group)
    if estimate_messages(selected()) > budget and latest_user is not None:
        if not shorten(latest_user):
            raise ValueError("System messages or protected context exceed prompt budget")
    prompt = selected()
    used = estimate_messages(prompt) + overhead_tokens
    if used > context_limit - reserve:
        raise ValueError("System messages exceed prompt budget")
    return (
        prompt,
        {"used": used, "limit": context_limit, "estimated": True, "truncated_messages": len(affected)},
        reserve,
        tuple(sorted(keep)),
    )


def prepare_context(
    messages: list[dict], context_limit: int = DEFAULT_CONTEXT_LIMIT
) -> tuple[list[dict], dict[str, int | bool], int]:
    """Return the bounded prompt and metadata without changing caller history."""
    prompt, context, reserve, _ = prepare_context_details(messages, context_limit)
    return prompt, context, reserve
