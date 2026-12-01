.PHONY: run prod stage stop stop-stage test test-container
run:
	docker compose up --build -d
	@echo "Production workbench: http://localhost:8501"
prod: run
stage:
	docker compose --profile stage up --build -d lmm_pipeline_stage
	@echo "Staging workbench: http://localhost:8502"
stop:
	docker compose down
stop-stage:
	docker compose --profile stage stop lmm_pipeline_stage
test:
	python -m pytest -q
test-container:
	docker compose run --rm lmm_pipeline_app sh -c 'pip install ".[test]" && python -m pytest -q'
