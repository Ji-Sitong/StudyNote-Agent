"""Run the local learning workbench with ephemeral credentials by default."""

import os
import secrets

import uvicorn


def main():
    if not os.getenv("AGENT_TOKENS"):
        os.environ["AGENT_TOKENS"] = secrets.token_urlsafe(24)
    uvicorn.run(
        "services.agent.api:create_app",
        factory=True,
        host="127.0.0.1",
        port=8765,
        access_log=False,
    )


if __name__ == "__main__":
    main()
