
def get_saved_name(data, user_id: int):
    entry = data.setdefault("statics", {}).get(str(user_id), {})
    return entry.get("name")


def get_static(data, user_id: int):
    entry = data.setdefault("statics", {}).get(str(user_id), {})
    return entry.get("static", "—")
