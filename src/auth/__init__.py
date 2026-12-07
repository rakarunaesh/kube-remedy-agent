"""Caller identity for the MCP server and executor: token -> identity name.

Backends: StaticTokenAuth (dev), FakeAuth (evals), TokenReviewAuth (cluster). SPIFFE is optional later.
"""
