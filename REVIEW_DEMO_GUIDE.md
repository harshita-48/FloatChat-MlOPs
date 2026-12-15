# FloatChat — Mini-Project Review Demo Guide

## Project title
**FloatChat – AI-Powered Conversational Interface for ARGO Ocean Data Discovery and Visualization**

## What the website demonstrates
FloatChat is a web application for exploring Argo ocean-profile observations. It combines a conversational interface, scientific data discovery, visual analytics and quality-aware measurements.

### Core workflow
1. Open FloatChat and choose the permanent Argo collection or temporary discovery workspace.
2. Ask a question in the chat, such as: `Show the temperature profile from surface to deep water.`
3. Inspect the generated explanation, chart, result table and SQL used for the answer.
4. Use the world map and float discovery controls to find a float in a region and date range.
5. Prepare a selected Argo profile and explicitly upload it into the temporary session workspace before querying it.

## Five innovative analysis features
1. **Latest Observation Intelligence** — finds the newest quality-controlled record in the selected dataset and displays its actual measurement time, float, location, pressure and available variables.
2. **Ocean Anomaly Early-Warning Assistant** — screens temperature or salinity for unusual values using peer-profile or within-profile spike methods. Flags are candidates for scientific review, not confirmed ocean events.
3. **Multi-Float Comparison** — compares two to eight float IDs using profile counts, temperature summaries, salinity summaries and latest observation dates.
4. **Ocean Depth Explorer** — plots temperature or salinity across pressure bins. Pressure is labelled in dbar; it is not incorrectly presented as metres.
5. **Scientific Report Generator** — produces a downloadable text report with coverage, data counts, summary values, latest observation and limitations.

### Global latest available Argo observation
The top dashboard card separately checks the public Ifremer Argo profile index, downloads recent candidate profile files and selects the newest profile with paired quality-controlled pressure and temperature values. It displays the actual pressure-temperature pairs, float ID, cycle, UTC observation timestamp, coordinates, QC flags and source profile link.

**Scientific wording:** this is the *latest available Argo observation*, not a continuous live sensor feed. Argo floats collect profiles and transmit them after surfacing; the displayed observation time is the time recorded by the float. The global card is separate from the bounded historical permanent database.

## Suggested 4-minute review demonstration
- **0:00–0:30 — Introduction:** Explain that Argo floats collect ocean profiles and FloatChat makes those observations easier to query and visualize.
- **0:30–1:10 — Conversational interface:** Ask a temperature or salinity question. Point out the natural-language answer, chart and supporting table/SQL.
- **1:10–1:45 — Global latest observation:** Refresh the global card. Explain the actual temperature-pressure pairs, observation timestamp, float ID and QC flags.
- **1:45–2:25 — Float discovery:** Choose a location and date range, search for floats, inspect a result and prepare a profile for the temporary workspace.
- **2:25–3:25 — Innovation lab:** Run an anomaly scan, compare floats, explore a vertical profile and generate a report. You can select the most relevant two or three if time is short.
- **3:25–4:00 — Conclusion:** Emphasize that the system combines discovery, quality-aware analysis and accessible natural-language interaction.

## Run the website on Windows
1. Extract the ZIP file.
2. Open the `FloatChat_Website` folder.
3. Double-click `Start FloatChat.cmd`.
4. Wait for the local server to start, then open `http://127.0.0.1:8000`.
5. For arbitrary AI-generated questions, open **Groq settings**, enter your own Groq API key and save it. Do not share your key.
6. Without a key, use the clearly labelled example mode for supported demonstration questions; local anomaly tools and the global latest-observation card do not require a Groq key.

## Important limitations to explain honestly
- The bundled permanent collection is a bounded historical dataset; it is not the entire global Argo archive.
- The global latest card checks the public catalogue when refreshed. Upstream availability and network connectivity affect retrieval.
- Argo observations are profile-based and are not continuous real-time readings.
- Anomaly results are screening flags, not proof of an environmental event.
- Pressure in Argo files is measured in dbar. Do not call it depth in metres without a conversion and stated approximation.
- A Groq API key is needed for arbitrary natural-language-to-SQL questions. Never claim that example mode supports every possible question.

## Likely panel questions
**Q: What is Argo?**  
A: Argo is a global ocean-observation programme that uses autonomous profiling floats to collect measurements such as pressure, temperature and salinity.

**Q: What makes FloatChat innovative?**  
A: It combines natural-language data querying with global profile discovery, actual latest available measurements, anomaly screening, multi-float comparison, vertical-profile exploration and scientific report generation.

**Q: Is the latest reading live?**  
A: No. It is the newest usable profile available from the Argo catalogue at the time of retrieval. The page displays the float's observation timestamp.

**Q: How do you ensure data quality?**  
A: The parser uses Argo quality-control flags and only exposes accepted measurement values with QC flags 1 or 2. The interface also displays QC information for the global latest profile.

**Q: Does an anomaly mean an ocean disaster?**  
A: No. It is a statistical screening result that needs scientific validation and context.

**Q: Why use pressure instead of depth?**  
A: Argo reports pressure in dbar. Pressure and depth are related but are not identical, so FloatChat labels the measured quantity accurately.

**Q: What happens when there is no internet?**  
A: Previously ingested permanent data and local example queries can still be explored. Public float discovery and global latest retrieval need internet access.
