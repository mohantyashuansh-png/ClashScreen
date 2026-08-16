@echo off
echo Starting ClashScreen backend...
call clashscreen-env\Scripts\activate
start "" http://localhost:8000/app/index.html
uvicorn main:app --reload --host 0.0.0.0 --port 8000
