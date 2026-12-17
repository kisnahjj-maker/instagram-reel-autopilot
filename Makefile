.PHONY: dev live test seed lint docker-up docker-down

dev:
	python3 -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

# Full bootstrap (venv, deps, ffmpeg/ffprobe fallback, .env, seed) then serve.
# PREVIEW_HOST=https://<public-host> also rewrites PUBLIC_BASE_URL for a
# hosted/embedded preview.
live:
	./scripts/bootstrap.sh --run

test:
	python3 -m pytest

seed:
	python3 -m app.seed

lint:
	python3 -m ruff app tests || true

docker-up:
	docker compose up --build

docker-down:
	docker compose down
