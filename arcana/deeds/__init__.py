"""arcana/deeds — one implementation of every action of the practice (ADR-0083, the shape of core/deeds).

Rules: the owner is required; twice is once; what is written goes to the journal in the same transaction, so it can be
taken back. Callers come through core/arcana_gate only: at the move of Arcana that door changes and they stay. Words and
buttons stay in the channel.
"""
