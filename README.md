# ClashScreen

> **ClashScreen** is an intelligent pre-construction geospatial tool designed to prevent multi-million dollar infrastructure delays. By combining Gemini 2.5 Document Intelligence, MapLibre 3D rendering, and automated Shapely spatial analysis, ClashScreen instantly translates messy tender PDFs into interactive 3D clash-detection maps—identifying right-of-way violations and unregistered structures before a single shovel hits the dirt.

## 🌟 The "Wow" Factor
ClashScreen provides a cinematic, dark-mode 3D map with extruded buildings color-coded by risk. It features a complete interactive case-file system for every single building footprint intersecting with proposed infrastructure alignments.

## 🛠 Deep Technical Complexity
This project integrates multiple cutting-edge technologies into a single cohesive platform:
*   **Geospatial processing**: GeoPandas, Shapely, UTM coordinate projections.
*   **Generative AI Document Intelligence**: Gemini 2.5 Flash parsing messy PDFs into structured JSON.
*   **Computer Vision**: YOLOv8 & Gemini for unregistered structure detection from satellite imagery.
*   **High-performance WebGL**: deck.gl + MapLibre.
*   **Engineering Interoperability**: Generates actual DXF CAD files for civil engineers.

## ⚡ Solving a Billion-Dollar Problem
Infrastructure projects are notoriously delayed by right-of-way disputes and unregistered buildings. ClashScreen is a system that prevents multi-million dollar construction delays by pre-emptively analyzing proposed route corridors.

## 🚀 The "We Thought of Everything" Polish
*   **Audit Trail:** Persistent SQLite database for audit trails.
*   **Intelligent Fallbacks:** Gracefully falls back from cloud APIs to local models (YOLO) or cached data to ensure demos and production always work.
*   **Exports:** Export to CAD (DXF), GeoJSON, and CSV.

## ⚙️ How to Run
1. Create a virtual environment: `python -m venv clashscreen-env`
2. Activate it: `.\clashscreen-env\Scripts\activate` (Windows) or `source clashscreen-env/bin/activate` (Mac/Linux)
3. Install requirements: `pip install -r requirements.txt`
4. Copy `.env.example` to `.env` and add your API Keys.
5. Fetch initial data: `python scripts/fetch_data.py`
6. Run the server: `uvicorn main:app --reload`
7. Open `http://localhost:8000` in your browser.
