"""Decides which source records are the same person.

The export has no shared ID, full birth date or address, so records are joined only when
last name, birth year, sex and a usable phone are equal AND the first names are the same or
a known nickname pair. A near miss is reported as a possible duplicate, never joined:
calling the wrong person is worse than leaving a duplicate for a human.
"""
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from itertools import combinations

from app.normalize import Member

RULE = "last name + birth year + sex + phone + first name or nickname"

# nickname -> the full names it can stand for
NICKNAMES = {
    "abby": "abigail", "al": "albert alan alfred", "alex": "alexander alexandra alejandro alejandra",
    "andy": "andrew", "ale": "alejandro alejandra", "becky": "rebecca", "ben": "benjamin", "beth": "elizabeth",
    "betty": "elizabeth", "bea": "beatriz beatrice", "bill": "william", "bob": "robert", "bobby": "robert",
    "cathy": "catherine", "charlie": "charles", "chuck": "charles", "chris": "christopher christine",
    "dan": "daniel", "dave": "david", "deb": "deborah", "des": "desmond", "dick": "richard", "don": "donald",
    "ed": "edward", "eddie": "edward", "frank": "francis francisco", "greg": "gregory", "hal": "harold",
    "harry": "harold henry", "jack": "john", "jen": "jennifer", "jim": "james", "joe": "joseph", "jon": "jonathan",
    "kate": "katherine catherine", "kathy": "katherine catherine", "katie": "katherine catherine",
    "larry": "lawrence", "liz": "elizabeth", "lola": "dolores", "lupe": "guadalupe", "maggie": "margaret",
    "matt": "matthew", "meg": "margaret", "mike": "michael", "nick": "nicholas", "paco": "francisco",
    "pancho": "francisco", "pat": "patrick patricia", "patty": "patricia", "peggy": "margaret", "pepe": "jose",
    "ray": "raymond", "rick": "richard", "rob": "robert", "ron": "ronald", "sam": "samuel samantha",
    "stan": "stanley", "steve": "steven stephen", "sue": "susan", "ted": "theodore edward", "tom": "thomas",
    "tony": "anthony antonio", "trish": "patricia", "vern": "vernon", "walt": "walter", "wally": "walter",
    "will": "william",
}


def key(name: str) -> str:
    """Lower case, without accents or punctuation, so 'José' equals 'jose'."""
    plain = unicodedata.normalize("NFKD", name)
    return "".join(c for c in plain.casefold() if c.isalnum())


def same_first_name(a: str, b: str) -> bool:
    def meanings(name: str) -> set[str]:
        return {key(name), *NICKNAMES.get(key(name), "").split()}

    return not meanings(a).isdisjoint(meanings(b))


def same_person(a: Member, b: Member) -> bool:
    """Assumes last name and birth year are already equal (see group)."""
    return (
        same_first_name(a.first_name, b.first_name)
        and a.phone is not None and a.phone == b.phone
        and a.sex is not None and a.sex == b.sex
    )


def group(members: Sequence[Member]) -> tuple[list[list[str]], list[tuple[str, str]]]:
    """Returns (groups of member_ids that are one person, pairs that might be)."""
    blocks = defaultdict(list)
    for member in sorted(members, key=lambda m: m.member_id):
        blocks[key(member.last_name), member.birth_year].append(member)

    groups, possible = [], []
    for block in blocks.values():
        # Join linked records, then keep the group only if EVERY pair in it matches.
        # Otherwise "Pat" could chain Patrick and Patricia together.
        group_of = {m.member_id: [m] for m in block}
        for a, b in combinations(block, 2):
            if same_person(a, b) and group_of[a.member_id] is not group_of[b.member_id]:
                joined = group_of[a.member_id] + group_of[b.member_id]
                for m in joined:
                    group_of[m.member_id] = joined
        for joined in {id(g): g for g in group_of.values()}.values():
            if all(same_person(a, b) for a, b in combinations(joined, 2)):
                groups.append(sorted(m.member_id for m in joined))
            else:
                groups.extend([m.member_id] for m in joined)
        where = {member_id: index for index, g in enumerate(groups) for member_id in g}
        for a, b in combinations(block, 2):
            if where[a.member_id] != where[b.member_id] and same_first_name(a.first_name, b.first_name):
                possible.append((a.member_id, b.member_id))
    return groups, possible
