# Opportunity Radar

End-to-end AI job/internship scraping, PostgreSQL + SHA-256 deduplication, local Ollama extraction (`llama3.2`), tool-calling matching agent with deterministic resume skill verification, evaluation benchmarks, and MCP server (`src/mcp_server/server.py`).

## Benchmarks
- Extraction (`ollama/llama3.2` `v1` vs `v2`): 100.0% schema valid; `v@2 avg latency **2957.3 ms** at **(0.00% / $0.00)**.
- Matching (`ollama/llama3.2`): **100.0%** resume skill grounding precision at **$0.00**.
