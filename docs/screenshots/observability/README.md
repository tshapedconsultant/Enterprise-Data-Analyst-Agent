# LangSmith observability screenshots

The [Production observability](../../../README.md#-production-observability) section of the
main README references four screenshots from the LangSmith dashboard. Capture them
against a **real run** and save them here with the exact filenames below so the README
images resolve.

## How to generate traces

1. Set the LangSmith variables in your `.env` (see the README Configuration table):
   ```bash
   LANGCHAIN_TRACING_V2=true
   LANGCHAIN_API_KEY=your-langsmith-api-key
   LANGCHAIN_PROJECT=enterprise-data-analyst-agent
   LANGCHAIN_ENDPOINT=https://api.smith.langchain.com
   ```
2. Run a few representative queries (exercises different paths through the graph):
   ```bash
   python examples/verify_observability.py
   ```
   Or use the web UI / `POST /run` with queries such as:
   - "Analyze the profit margins for the last quarter."
   - "What are the revenue trends for Q1 and Q2?"
   - "Our sales dropped 15% last month. Analyze and suggest recovery strategies."
3. Open <https://smith.langchain.com>, select the `enterprise-data-analyst-agent`
   project, and capture the views below.

## Required files

| Filename | What to capture |
| --- | --- |
| `01-runs-overview.png` | The project **Runs** list showing several recent runs with the agent tags (`supervisor`, `data_analyst`, `business_strategist`) visible. |
| `02-run-detail-trace.png` | A **single run** opened to show the full chain trace tree (supervisor → Data_Analyst → tool call → Business_Strategist). |
| `03-latency-tokens.png` | The **latency and token usage** breakdown for one complex run. |
| `04-governance-metadata.png` | The **Metadata** tab of a run showing `user_query`, `session_id`, `agent_version`, and `timestamp`. |

Use descriptive crops (hide any personal API keys/emails in the chrome). PNG format keeps
the README images crisp.
