import re


def format_claims(text):
    """Put each numbered claim in its own paragraph.

    A token like "4." starts a new claim only when 4 is the next claim number,
    so "...the form of claim 1." inside a later claim is not split off.
    """
    if not isinstance(text, str) or not text.strip():
        return ""
    text = text.strip()

    # Remove the "Claims (20)" header if present
    text = re.sub(r"^claims\s*(?:\(\d+\))?\s*:?\s*", "", text, flags=re.I)

    parts, current, expected = [], [], 1
    for word in text.split():
        if word == f"{expected}.":
            if current:
                parts.append(" ".join(current))
            current = [word]
            expected += 1
        else:
            current.append(word)
    if current:
        parts.append(" ".join(current))

    return "\n\n".join(parts).strip()
