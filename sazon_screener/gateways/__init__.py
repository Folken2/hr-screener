"""Messaging-app gateway helpers for sazon-screener.

`_common` holds the shared adapter layer between an external messaging
platform and the ADK agent that powers this service: session-key composition,
session bootstrap and in-process agent invocation. The cron scheduler and its
delivery path are the current consumers.
"""
