# Security and privacy

This research SDK assumes a trusted local machine, trusted helpers and one serial caller per session. Keep model files, helper paths and optional plugin implementations under host control. Permission checks do not sandbox arbitrary Python code. Treat memory estimates and cancellation as best effort.

The SDK translation path starts a dedicated loopback Ollama process. Other users or processes with local access may reach loopback services. Older low-level adapters and opt-in live tests can target a configured server. Do not grant exclusive management of a shared endpoint.

Decision traces, exports and exceptions may contain inputs or outputs. Optional history stores aggregate statistics. Reuse can retain translated text in memory. End the session before switching users. Avoid sensitive inputs and review generated text.

For a vulnerability, use GitHub private vulnerability reporting when enabled. Otherwise request a private contact from the maintainer without revealing details. Never include secrets, private logs or exploit details in public issues. This SDK has no supported production branch.
