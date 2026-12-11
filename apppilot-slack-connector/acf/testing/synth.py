"""Synthetic people for scale and messy-data tests (the diagram's "SynthTesting").

Deterministic for a given seed, so failures are reproducible. With messy=True roughly:
  8% non-ASCII names, 5% apostrophes or hyphens, 6% missing email, 3% duplicate
  display names, 10% disabled, 15% not seen for 90+ days, 2% service accounts.
Connectors turn these people into vendor records (e.g. AD entries) for their fakes.
"""
from __future__ import annotations

import random
from dataclasses import dataclass

FIRST = ["Priya", "Tom", "Ana", "Li", "Sam", "Omar", "Grace", "Ivan", "Mei", "Kofi", "Sara", "Raj"]
LAST = ["Shah", "Ng", "Ruiz", "Wei", "Cole", "Haddad", "Okafor", "Petrov", "Lin", "Mensah", "Berg", "Iyer"]
MESSY_FIRST = ["Seán", "Zoë", "José", "Łukasz", "Ana-María", "Søren", "Nuño", "Иван", "李"]
MESSY_LAST = ["O'Brien", "D'Souza", "García-López", "Ødegaard", "Müller", "Nguyễn"]
DEPTS = ["Finance", "Sales", "Engineering", "Support", "HR", None]


@dataclass
class Person:
    login: str
    first: str
    last: str
    email: str | None
    department: str | None
    enabled: bool
    days_since_login: int | None
    service: bool = False


def people(n: int, seed: int = 7, messy: bool = True, domain: str = "corp.example") -> list[Person]:
    rnd = random.Random(seed)  # noqa: S311  # nosec B311
    out: list[Person] = []
    seen: set[str] = set()
    for i in range(n):
        r = rnd.random()
        first = rnd.choice(MESSY_FIRST) if messy and r < 0.08 else rnd.choice(FIRST)
        last = rnd.choice(MESSY_LAST) if messy and 0.08 <= r < 0.13 else rnd.choice(LAST)
        service = messy and rnd.random() < 0.02
        base = (f"svc-app{i}" if service else
                f"{first[0]}{last}".lower().encode("ascii", "ignore").decode().replace("'", "")[:15] or f"user{i}")
        login = base
        k = 1
        while login in seen:            # keep logins unique (as AD enforces)
            k += 1
            login = f"{base[:13]}{k}"
        seen.add(login)
        out.append(Person(login=login, first=first, last=last,
                          email=None if messy and rnd.random() < 0.06 else f"{login}@{domain}",
                          department=rnd.choice(DEPTS), enabled=not (messy and rnd.random() < 0.10),
                          days_since_login=(None if rnd.random() < 0.05 else
                                            rnd.randint(91, 400) if messy and rnd.random() < 0.15 else
                                            rnd.randint(0, 30)),
                          service=service))
    return out
