"""Scheme name aliases: the normalised names a person might type for a scheme."""
import re

HOUSE_SUFFIXES = (" mutual fund", " asset management company", " asset management",
                  " amc", " limited", " ltd")
SWAPS = (("prudential", "pru"), ("&", "and"))


def normalise_name(name: str) -> str:
    """Lower case, '&' as 'and', no punctuation, single spaces."""
    text = name.lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def short_house(house: str | None) -> str:
    text = normalise_name(house or "")
    for suffix in HOUSE_SUFFIXES:
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
    return text


def _strip_plan_words(name: str) -> str:
    return re.sub(r"\b(direct|regular)?\s*(plan)?\s*(growth|idcw|dividend)?\s*(option)?$", "",
                  name).strip()


def scheme_aliases(scheme_name: str, fund_name: str | None, fund_house: str | None,
                   extra_names: tuple[str, ...] = ()) -> set[str]:
    """All aliases for one scheme. `extra_names` are registry names for the ISIN."""
    names = {scheme_name, fund_name or "", *extra_names}
    base = {normalise_name(n) for n in names if n}
    aliases = set(base)
    house = short_house(fund_house)
    for name in list(base):
        core = _strip_plan_words(name)
        for variant in {core, re.sub(r" fund$", "", core)}:
            if not variant:
                continue
            aliases.add(variant)
            aliases.add(variant + " direct")
            aliases.add(variant + " direct growth")
            aliases.add(variant + " direct plan")
            if house and not variant.startswith(house):
                aliases.add(f"{house} {variant}")
        if "prudential" in name:
            aliases.add(name.replace("prudential", "pru"))
    return {a for a in aliases if len(a) >= 4}
