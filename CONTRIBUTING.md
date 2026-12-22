# Contributing

Issues and pull requests are welcome. For security problems, see [SECURITY.md](SECURITY.md).

You need [uv](https://docs.astral.sh/uv/) and `make`:

```sh
make setup
make check    # linter, type checker and tests, the same as CI
```

The tests don't need a Seerr. They run against a fake one, `tests/fake_seerr.py`.

- Add a test when you change what the code does.
- Models work from the tool names, descriptions and answers, so keep them short and plain. If you change one, try it
  with a small local model too.
- A tool that changes something in Seerr has to be marked as one, and stay within the limits per call and per day.
- Nothing a tool returns may hold an address, an account name or a key.

## Finding forgotten titles

The scripts in `evals/` measure how often the right title is found. They read from the Seerr in your environment and
request nothing.

```sh
uv run evals/run.py                                                # after a change in identify.py or names.py
OLLAMA_URL=http://127.0.0.1:11434 uv run evals/ask.py qwen3.5:9b   # after a change to the wording in server.py
```

The results so far, with up to eight titles in each list:

| What it was given | First in the list | In the list |
| --- | --- | --- |
| Clues written by hand | 20 of 24 | 23 |
| Clues and guesses from Qwen3.5 9B | 24 of 32 | 28 |
| Questions in Norwegian to Qwen3.5 9B | 33 of 48 | 38 |

## When Seerr changes

`tests/test_contract.py` checks the endpoints in use against Seerr's own API description. CI does it every week with
Seerr's development branch. To run it yourself:

```sh
curl -fsSLo /tmp/seerr-api.yml https://raw.githubusercontent.com/seerr-team/seerr/develop/seerr-api.yml
SEERR_API_DESCRIPTION=/tmp/seerr-api.yml uv run pytest tests/test_contract.py
```
