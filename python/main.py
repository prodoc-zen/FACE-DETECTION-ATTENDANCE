import os

import uvicorn


if __name__ == "__main__":
    host = os.getenv("PYTHON_API_HOST", "0.0.0.0")
    port = int(os.getenv("PYTHON_API_PORT", "8001"))

    uvicorn.run("api:app", host=host, port=port, reload=True)
