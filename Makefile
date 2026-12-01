.PHONY: run stop clean logs status install-r-packages install-python-deps dev

# ── Docker Commands ──────────────────────────────────────────────────────────

run:
	docker-compose up --build -d
	@echo ""
	@echo "╔══════════════════════════════════════════════════════╗"
	@echo "║  LMM/GLMM Pipeline running at http://localhost:8501 ║"
	@echo "╚══════════════════════════════════════════════════════╝"

stop:
	docker-compose down

clean:
	docker-compose down -v
	rm -rf data_store/*.duckdb

logs:
	docker-compose logs -f

status:
	docker-compose ps

# ── Local Development ────────────────────────────────────────────────────────

install-python-deps:
	pip install -r requirements.txt

install-r-packages:
	Rscript -e "install.packages(c('lme4', 'lmerTest', 'glmmTMB', 'DHARMa', 'car', 'emmeans', 'performance', 'jsonlite', 'readxl'), repos='https://cloud.r-project.org/')"

dev:
	streamlit run app.py --server.port=8501
