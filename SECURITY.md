# Security

Please report vulnerabilities privately under *Security → Report a vulnerability* in this repository, not in an issue.
Say how to reproduce it and when you last updated, and leave out keys, tokens and addresses.

This is a one-person project. Fixes go to `main`, and there are no older versions to patch.

## Before you run it

- The API key gives full access to Seerr. The server only acts as the one user you choose, and has no tool that deletes,
  approves or changes settings, but anyone who gets hold of the key can do all of that. Prefer `SEERR_API_KEY_FILE`.
- Anyone who has `SCOUT_TOKEN` can search, request titles and see that user's requests. Run one server per person if you
  need to tell them apart.
- HTTP isn't encrypted. Put a reverse proxy with TLS in front if it leaves the machine or a network you trust.
- Titles and plots come from TMDB, where anyone can write. The server cleans them and tells the model to treat them as
  information, but a model can still be fooled. That's why the limits are in the server, and why no tool can delete.
