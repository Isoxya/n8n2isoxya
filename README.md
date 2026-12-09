# n8n2isoxya

Builds an [Isoxya](https://github.com/Isoxya/desktop) extension from n8n
integration metadata. Each n8n operation becomes one Isoxya action that posts
to the endpoint you supply, or runs a local command. Credentials are action
inputs, never baked into the extension.

## Install

```sh
pip install -e .
```

## Build an extension

```sh
python -m n8n2isoxya integration.json -o my_extension.isy
```

The input is a JSON file. The smallest useful one looks like this:

```json
{
  "name": "Example Integration",
  "operations": [
    {
      "name": "Create Item",
      "endpoint": "https://n8n.example/webhook/create",
      "parameters": [
        {"name": "item", "type": "string", "required": true},
        {"name": "count", "type": "number", "default": 2}
      ]
    }
  ]
}
```

n8n node-style metadata works too: `displayName`/`name` for names and
`properties` instead of `parameters`. An operation with `command` instead of
`endpoint` runs that command with the parameter values on stdin.

Install the resulting `.isy` file from Isoxya's Extensions page.

## Fetch official n8n nodes

```sh
python scripts/fetch_n8n_integrations.py -o integrations/
python -m n8n2isoxya integrations/ActionNetwork.json -o action_network.isy
```

The fetcher lists the nodes in `n8n-io/n8n` and writes one metadata file per
integration. `GITHUB_TOKEN` raises the API limit; `--limit` fetches only the
first few integrations.

## Publishing

The GitHub Actions workflow runs weekly and on releases. It fetches the nodes,
builds the extensions and commits them to
[Isoxya/extensions](https://github.com/Isoxya/extensions). Catalog writes use
the `EXTENSIONS_TOKEN` repository secret. No credentials are written into
generated extensions or printed in the workflow.

## Tests

```sh
python -m unittest discover -s tests -t .
```

Licensed under GPL-3.0-or-later. See [COPYING](COPYING).
