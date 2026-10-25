def normalize_part_number(raw):
    """Uppercase, and keep only letters and digits. Spaces and hyphens drop out."""
    return "".join(character for character in (raw or "").upper() if character.isalnum())
