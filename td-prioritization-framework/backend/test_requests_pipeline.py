import os
import sys
import logging

# Ensure backend is in python path
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from app.models.pipeline import PipelineConfig
from app.services.pipeline import run_full_analysis

logging.basicConfig(level=logging.INFO)

def run():
    config = PipelineConfig(
        repo_url="https://github.com/psf/requests.git",
        shallow_clone=True,
    )
    result = run_full_analysis(config)
    print("FINISHED ANALYSIS")
    print(f"Total files: {result.total_files_analyzed}")
    print(f"Errors: {result.errors}")
    print(f"Top shifted: {[a.file_path for a in result.evaluation.most_reprioritized[:3]]}")
    print(f"Top 3 proposed artifacts: {[a.file_path for a in result.artifacts[:3]]}")

if __name__ == "__main__":
    run()
