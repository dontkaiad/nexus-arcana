"""core/owner.py — an owner filter is never optional.

A read that filters by owner asks `require_owner` for the value: with an empty one the query is refused, it does not
quietly return everybody's rows. A background job that really needs every owner calls a method that says so in its name.
"""
from __future__ import annotations


class NoOwner(ValueError):
    """A query of somebody's records was asked without saying whose."""


def require_owner(user_id: str | None) -> str:
    if not user_id:
        raise NoOwner("a read of owned records needs an owner")
    return user_id
