def _get_static_entry(data, user_id: int):
    if not isinstance(data, dict):
        return None

    try:
        user_id = int(user_id)
    except (TypeError, ValueError, OverflowError):
        return None

    if user_id <= 0:
        return None

    statics = data.get("statics")

    if not isinstance(statics, dict):
        return None

    entry = statics.get(str(user_id))

    if not isinstance(entry, dict):
        return None

    return entry


def get_saved_name(data, user_id: int):
    entry = _get_static_entry(data, user_id)

    if entry is None:
        return None

    name = entry.get("name")

    if not isinstance(name, str):
        return None

    name = name.strip()

    return name or None


def get_static(data, user_id: int):
    entry = _get_static_entry(data, user_id)

    if entry is None:
        return "—"

    static = entry.get("static")

    if static is None:
        return "—"

    static = str(static).strip()

    if not static:
        return "—"

    # Защита от случайных Discord-упоминаний.
    static = (
        static
        .replace("@", "@\u200b")
        .replace("<", "‹")
        .replace(">", "›")
    )

    return static