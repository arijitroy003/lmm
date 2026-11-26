.PHONY: run stop test test-container
run:
	docker compose up --build -d
	@echo "Mixed-model workbench: http://localhost:8501"
stop:
	docker compose down
test:
	python -m pytest -q
test-container:
	docker compose run --rm lmm_pipeline_app sh -c 'pip install ".[test]" && python -m pytest -q'
