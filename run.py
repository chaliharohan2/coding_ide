"""Start Maintenance Studio:  python run.py   then open http://127.0.0.1:8080"""
import uvicorn

from ide import config

if __name__ == "__main__":
    print(f"Maintenance Studio on http://{config.IDE_HOST}:{config.IDE_PORT}")
    print(f"  app:   {config.APP_DIR}  (live on port {config.APP_PORT})")
    print(f"  model: {config.LLM_PROVIDER} {config.LLM_BASE_URL if config.LLM_PROVIDER != 'mock' else ''} {config.LLM_MODEL}")
    uvicorn.run("ide.server:app", host=config.IDE_HOST, port=config.IDE_PORT, log_level="warning")
