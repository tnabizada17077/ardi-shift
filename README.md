<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/ardi-light.png">
  <img src="brand/ardi.png" alt="ARDI" width="232">
</picture>


**A shift handover app for Azerbaijani industrial teams**  
Sənaye 4.0 Hackathon · 2026 · Python · Streamlit · SQLite

An outgoing worker says a leaking hose has been temporarily clamped. The next crew needs to know which press is affected, whether operation is restricted and who still has to replace the hose. ARDI turns mixed Azerbaijani and Russian notes into a handover with source quotes, outstanding issues and an assigned recipient.

[Try the interactive demo](https://tnabizada17077.github.io/ardi-shift/) · [35-second captioned walkthrough](docs/walkthrough.mp4) · [Evaluation and pilot plan](docs/VALIDATION.md) · [Architecture](docs/architecture.png)

![Worker briefing with unresolved issues and pending receipts](docs/briefing.png)

[Phone layout and setup](docs/MOBILE.md)

**The public demo opens without a login or AI API key.** Explore a fictional shift briefing, acknowledge a prepared handover and open the weekly timeline. The demo never accesses your microphone or sends data to an AI provider. Live agents, voice transcription and AI-generated handovers require a separately configured local app.

Build it locally with `python build_demo.py preview` after installing dependencies. Only publish the generated preview directory.

## Try it locally

Use a clean copy on one machine. Tested with Python 3.10 on Windows. In a PowerShell terminal in the project folder run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1
```

1. Open http://127.0.0.1:8501 and create the first local **admin** account with a password of at least 12 characters. There is no shipped password.
2. For an offline tour in a disposable copy, open the admin sidebar and choose **Demo ilə əvəz et**. This replaces the entire history and drafts. Select a day in the preceding week if the current timeline has few entries.
3. In **Admin → İşçilər**, create two employees in the same department with different codes and passwords. Assign shifts. Use separate browser sessions to try their accounts.
4. Explore **Sİ monitorinqi → İnteraktiv nümunə** without a key. Change Cyrillic notes from 2 to 6 out of 10 to see a 40 percentage point increase. The example writes no handover data.

For live extraction, copy `env.example` to `.env` only if the file does not already exist. Set `LLM_PROVIDER` and its key, then restart the server. Gemini uses per-agent defaults unless `LLM_MODEL` overrides them. Voice always requires Gemini. Provider model IDs and availability depend on your account. Live calls send selected context or audio externally and may incur charges. Use synthetic notes for demos.

## What each role can do

| Role | Workflow |
|---|---|
| [Usta](docs/handover.png) | Review a briefing, type or dictate a note, save a draft and acknowledge assigned handovers. |
| [Mühəndis](docs/history.png) | Inspect technical details, search department history and export PDF, CSV, JSON or Markdown. |
| [Nəzarətçi](docs/timeline.png) | Review the weekly grid, team schedule, history and reports across areas. |
| [Admin](docs/admin.png) | Manage employees, permissions, equipment, schedules and the [quality monitor](docs/monitor.png). |

Workers and engineers see their own department plus shared records marked **Hamısı**. Their identity and assignment come from the login and roster. An overnight shift belongs to its start date until 08:00 server time. Off-duty employees cannot start handovers. A draft can be restored under the same account, work date, area and shift. Use **Qaralamanı saxla** before leaving the page. Unsaved keystrokes are not recoverable.

![Weekly timeline of synthetic handovers](docs/timeline.png)

## How the system works

![Agent flow, review steps and persistent stores](docs/architecture.png)

- **Context engineering** limits what each agent receives. The coordinator routes the note first. Extraction receives equipment aliases and scoped open issues. Q&A ranks up to 24 permitted items and validates cited IDs. The auditor compares claims with the note without seeing the extractor's reasoning.
- **Human review** matters when two faults affect one machine. Only a valid link to an earlier open item on the same equipment in the same area can close it. The sender must also check the matching issue. The assigned recipient acknowledges mandatory entries before accepting.
- **Persistence** uses SQLite transactions for ID allocation, publication and receipts. Abandoned drafts may leave gaps in numbering. Repeated legacy codes stay visible for review. PDF export requires Arial or the full DejaVu Sans family.
- **Monitoring** separates changes in input mix, output warnings and performance on labelled cases. The [drift simulator](docs/simulator.png) and offline replay use synthetic or archived data. No field improvement or current model accuracy is claimed.

## Reproduce the checks

From the activated environment run

```powershell
python -m unittest discover -s tests -v
python benchmark.py
```

The suite uses temporary databases and stubbed provider responses. It exercises all four roles, off-duty access, interrupted drafts, concurrent writes, closure confirmation, receipt races, citations, exports, drift and scoring. The GitHub Actions workflow runs the offline suite. See [validation](docs/VALIDATION.md) for paid tests, the 52-note dataset, rollback and pilot metrics.

## Limits and privacy

This is a local portfolio prototype. People must verify all AI output and follow site procedures. The app cannot establish physical safety or control equipment. It has no SCADA or CMMS integration. Authentication is intended for a local demo. A real deployment needs managed access, backup and retention policies, and independent safety review.

Do not run separate machines against a synced SQLite file. Keep one active host. Store credentials, recordings, databases, exports and pilot records outside public repositories. Share the clean source package. Never upload a working folder containing operational data.
