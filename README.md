# Conversational Shopping Advisor

Group 89 · **Mahender Singh** (2025AB05025), Ranga Abhishek Damodar, Khamitkar Ritesh Rajesh, and Nukavarapu Pardeev Chowdary.

Assignment 1 Phase I · Conversational AI · S1-26_AIMLCZG521 · P11

This advisor helps shoppers narrow a synthetic catalogue of 26 headphones, keyboards and monitors. It uses an actual LLM to interpret each shopping turn, keeps structured requirements across turns, and calls a validated SQLite catalogue-filter function. Category, maximum price, brand, and required and excluded features are hard constraints. Results are ranked by ascending price and then SKU. An explicit inventory question shows every product in the requested category while preserving the active search.

## Run the application

Use Python 3.10 or newer. Start a local model server first, then start the app in a second terminal.

1. Download the llama.cpp [b13104 release](https://github.com/ggml-org/llama.cpp/releases/tag/b13104) for your platform and make `llama-server` (or `llama-server.exe` on Windows) available on your PATH. Also download [Qwen2.5-1.5B-Instruct Q4_K_M GGUF](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/91cad51170dc346986eccefdc2dd33a9da36ead9/qwen2.5-1.5b-instruct-q4_k_m.gguf) into the project directory or specify its path in the command. The GGUF download is about 1.12 GB.
2. Start the model from a terminal. Leave it running.

   ```bash
   llama-server -m qwen2.5-1.5b-instruct-q4_k_m.gguf --alias qwen2.5-1.5b-instruct --host 127.0.0.1 --port 8090 -t 2 -c 4096 -np 1 --no-webui
   ```

3. In a second terminal, create and activate a virtual environment and start the app.

   ```bash
   python -m venv .venv
   # macOS/Linux: source .venv/bin/activate
   # Windows PowerShell: .venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   python -m streamlit run streamlit_app.py
   ```

Open the Streamlit URL shown in the terminal, usually http://localhost:8501. The app sends each bounded message and current structured requirements to the local model, which proposes a JSON plan. Local inference requires no API key. The model weights and server binaries are installed separately from the submission ZIP.

The default API is `http://127.0.0.1:8090/v1` with model ID `qwen2.5-1.5b-instruct`. Set `SHOP_LLM_BASE_URL`, `SHOP_LLM_MODEL`, `SHOP_LLM_TIMEOUT`, and if needed `SHOP_LLM_API_KEY` for a different OpenAI-compatible server that supports chat completions with JSON Schema. Use an HTTPS URL for a hosted endpoint. The captured evidence uses the local configuration. See `.env.example` and `evidence/model_runtime.txt` for settings and exact model provenance.

The app initializes `.runtime/advisor.sqlite3` from `data/catalogue.csv`. Set `SHOP_ADVISOR_DB` to select another writable database. For a terminal conversation, run:

```bash
python -m src.shopadvisor.cli --session demo
```

Reuse the same CLI session ID and database after a restart to resume the saved requirements. Separate Streamlit browser sessions receive separate IDs, and browser reload starts a new conversation. The sidebar shows requirements, **Start over** clears the active state, and **Show run details** exposes the live model request ID, usage and plan, SQLite memory and actual catalogue call.

## Try these conversations

| Type these turns in order | Expected result |
| --- | --- |
| `Aster noise cancelling headphones under 5,000 rupees` → `up to 5,000 rupees` | The strict cap yields no match. The inclusive cap then returns Aster Hush (HP05), retaining the other constraints. |
| `my budget is 15,000 rupees` → `monitors with usb-c` | The assistant asks for the category first, then returns MN04 and MN05 using the remembered budget. |
| `Cobalt mechanical keyboards up to 6000` → `exclude wired` | The assistant narrows the list from KB03 and KB06 to KB06. |
| `what all monitors you have` | Browse all eight monitors, sorted by price. Saved requirements stay in place. |
| `show requirements` → `start over` | Inspect and then clear the active requirements. |
| `I need a display I can connect with USB-C and spend no more than 14,999 rupees.` → `Make it 27 inches please.` | The model interprets both paraphrases; MN04 and MN05 narrow to MN05. |

Use `under` or `below` for a strict maximum and `up to` or `budget` for an inclusive maximum. Use amounts in whole rupees, including `5000`, `5,000 rupees`, or `5k`. Say `require mechanical`, `exclude wired`, `clear brand`, `clear features`, or `clear budget`. Repeat “exclude” before each unwanted feature. Type `help` for more examples.

| Category | Implemented feature vocabulary |
| --- | --- |
| Headphones | wireless, wired, noise cancelling (ANC), microphone |
| Keyboards | wireless, wired, mechanical, backlit |
| Monitors | USB-C, HDMI, 24-inch, 27-inch, 144 Hz |

Brands in the synthetic fixture are Aster, Cobalt, Juniper, Lumen, Nimble and Tern. The app reports the full match count and displays up to three verified recommendations. Catalogue questions such as “list all monitors” show the full category. Every item includes its fixture SKU. Changing categories retains the budget and clears brand and features from the old category. Mention the new brand or features in that same turn to apply them to the new category.

## Architecture

Streamlit and the CLI call `Advisor.turn` in `src/shopadvisor/advisor.py`. The loop loads the SQLite session, sends the normalized message and snapshot to the model, validates the returned plan, then merges the requested fields. Inference runs outside the write transaction. The loop rechecks the snapshot before committing and asks for a retry if another turn changed it. It chooses clarification, a control response, or the L4 catalogue call. The filter binds typed values, checks returned rows, and reports stable SKUs. The app formats catalogue-grounded responses. Invalid plans and model or tool errors preserve saved requirements. For category-only inventory questions, the model returns a schema-bound browse action. The validated category supplies the only filter, and browsing does not update saved state.

- `src/shopadvisor/llm.py` contains the system prompt, real HTTP request and per-request trace. The LLM interprets the turn, and the orchestrator calls the catalogue function using validated values.
- `src/shopadvisor/parser.py` and `models.py` contain schema, typed edit conversion and runtime validation.
- `src/shopadvisor/catalogue.py` implements the L4 filter and independent result checks.
- `src/shopadvisor/storage.py` implements L5 persistence, isolation and reset.
- `docs/architecture.png` and `docs/turn_flow.png` show the flow. Editable Graphviz sources are beside them.

## Reproduce the evidence

```bash
python tests/run_scenarios.py --output evidence
python -m unittest discover -s tests -v
```

With the model server running, the scenario runner invokes the actual CLI, requires successful inference IDs and completion-token evidence, saves raw JSON Lines, and writes `evidence/test_results.csv` and `evidence/run_summary.json`. Case S02 starts a new process with the same SQLite file and session key. Test expectations live in `tests/scenarios.json`. The offline unit suite uses labelled fixture plans to isolate validation and failure handling. Its log is `evidence/unit_tests.txt`. The browser log and live model failure probe are separate evidence files.

For browser checks, install Playwright, run `python -m playwright install chromium`, and start Streamlit before invoking the script. Adjust the port to match the server.

```bash
python -m pip install playwright==1.62.0
python -m playwright install chromium
python tests/browser_check.py --url http://localhost:8501
```

On a workstation with Chromium already installed, pass `--chromium /path/to/chromium`. The browser script takes screenshots of verified UI flows. The report-generation dependency is separate from application and test execution.

## Scope and limitations

The prompt and validators constrain the model to a small shopping vocabulary. Unsupported constraints, ranges, currency conversion, shopping outside the fixture, and OR alternatives are outside the supported domain. A model may misunderstand a paraphrase or reject a possible intent. Model startup and inference add latency. Check the visible constraints before relying on a recommendation. Prices and listings are synthetic. The app shows up to three results by ascending price and uses a local SQLite write transaction for a single-node teaching demo. The browser has per-session continuity, while the CLI supports explicit resume across processes. Phase II plan only: learn optional preferences from repeated, consented feedback and evaluate the resulting ranking.

## Group ownership and packaging

Read `CONTRIBUTIONS.md`, `docs/DEMO_GUIDE.md` and `docs/SUBMISSION.md`. The current implementation and run logs were prepared with Codex assistance. Each member must customize, execute, explain and verify their own contribution and disclose their actual AI use. Record real evidence in `docs/submission_details.json` and regenerate the PDF and single LMS ZIP after the four members have completed their checks.
