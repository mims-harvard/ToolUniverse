tu — ToolUniverse CLI
=====================

``tu`` is the command-line interface for ToolUniverse. It mirrors the compact-mode MCP tools so you can discover and call tools directly from your shell.

.. code-block:: bash

   tu <command> [options]

Output is human-readable by default. Add ``--json`` for pretty JSON or ``--raw`` for compact JSON (pipe-friendly).

---

Commands
--------

list
~~~~

List available tools. Default view shows category counts; add ``--categories`` to list tools within a category.

.. code-block:: bash

   tu list                               # category overview
   tu list --categories uniprot          # tools in a category
   tu list --mode basic --limit 20       # names + descriptions
   tu list --mode custom --fields name type category

Modes: ``names``, ``categories`` (default), ``basic``, ``by_category``, ``summary``, ``custom``

grep
~~~~

Search tools by text or regex.

.. code-block:: bash

   tu grep protein                       # substring search in names
   tu grep protein --field description
   tu grep '^UniProt' --mode regex

Fields: ``name`` (default), ``description``, ``type``, ``category``

find
~~~~

Find tools by natural-language query (keyword scoring, no API key needed).

.. code-block:: bash

   tu find 'protein structure analysis'
   tu find 'search for drug targets' --limit 5
   tu find 'gene expression' --categories GTEx ENCODE

info
~~~~

Show the schema for one or more tools.

.. code-block:: bash

   tu info UniProt_get_entry_by_accession
   tu info UniProt_get_entry_by_accession --detail brief
   tu info UniProt_get_entry_by_accession ChEMBL_get_molecule

run
~~~

Execute a tool. Arguments can be ``key=value`` pairs or a JSON string.

.. code-block:: bash

   tu run UniProt_get_entry_by_accession accession=P12345
   tu run list_tools '{"mode": "categories"}'

test
~~~~

Test a tool with example inputs and report pass/fail.

.. code-block:: bash

   tu test Dryad_search_datasets              # use built-in example inputs
   tu test MyAPI_search '{"q": "test"}'       # custom input

status
~~~~~~

Show how many tools are loaded and the top categories.

.. code-block:: bash

   tu status

report
~~~~~~

Name the cause of a misbehaving tool or skill and print the issue for you to
review and send. A plain **suggestion** to improve a tool or skill is welcome
too. **It sends nothing** — it prints the issue body and a link to the blank
issue form for you to paste it into.

Most tool failures are not defects in ToolUniverse's own code — a rate limit,
an anti-bot wall, an upstream outage, an argument the tool rejected — but the
maintainers still want to hear about almost all of them: a service that stays
down may need delisting or a fallback, and an argument refused after you
followed the tool's own description means that description is ambiguous.
``tu report`` names which kind you have and prints the issue for every one
except a missing API key on this machine, which only you can add.

It reproduces the call first, using the tool's own first test example unless
you pass ``--arguments``. Credentials, email addresses and home directories are
masked before the report is assembled, and the number masked is printed.

.. code-block:: bash

   tu report BiGG_get_model
   tu report UniProt_get_entry_by_accession --arguments '{"accession": "P05067"}'
   tu report Monarch_get_disease --kind wrong_result \
       --note "the search named for mouse returned no mouse gene" --no-run
   tu report --skill tooluniverse:literature-sweep --kind suggestion \
       --note "the ranked table should show the publication year"

``--kind`` accepts ``tool_failure`` (default), ``wrong_result``,
``declaration_mismatch``, ``documentation``, ``suggestion`` and ``other``. A
wrong answer that came back as a success, and a ``suggestion``, both leave no
error text to classify, so for those ``--note`` is the only evidence there is
and nothing is reportable without it. Pass ``--skill <name>`` instead of a tool
name to report a skill; the call is not reproduced for a skill.

``--prefill-url`` additionally prints a link with the issue fields already
filled in. It is off by default, and that is the whole point of the default: a
prefilled form carries its fields in the query string, so **opening that link
hands the report to GitHub before you press Submit** — the failing call's
arguments with it, which may say what you are researching — and closing the tab
does not take it back. A URL also travels further than a document: it looks
like an address, so it gets pasted into chats and tickets, carrying the report
along. The body is printed either way, and pasting it yourself sends nothing
until you submit.

The same thing is available to an agent as the ``ToolUniverse_report_problem``
tool.

build
~~~~~

Regenerate the static tool registry and coding-API wrapper files. Output defaults to ``.tooluniverse/coding_api/``; use ``--output`` to override.

.. code-block:: bash

   tu build
   tu build --output ./my_tools

serve
~~~~~

Start the MCP stdio server (equivalent to running ``tooluniverse``).

.. code-block:: bash

   tu serve

---

See Also
--------

- :doc:`toolspace` — configure which tools load via ``profile.yaml``
- :doc:`building_ai_scientists/compact_mode` — compact mode in MCP
