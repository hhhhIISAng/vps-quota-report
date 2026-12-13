# Contributing

Issues and pull requests are welcome.

- Keep the tool dependency-free (Python standard library only) and
  compatible with Python 3.9+.
- Never commit real panel URLs, node UUIDs, IP addresses, tokens or
  saved API responses from a live panel. Test fixtures must be fictional.
- Add or update tests for behaviour changes:

  ```bash
  PYTHONPATH=src python3 -m unittest discover -s tests -v
  ```

- If a Komari API shape changes, include a fictionalised sample of the
  new response shape in `examples/` and a parser test for it.
