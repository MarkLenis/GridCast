"""Azure ML training pipeline: history snapshot, pipeline steps, job spec and registry glue.

Steps run inside Azure ML from the package image; the rest runs in the `train`
workflow. Nothing here imports an Azure SDK, so all of it runs and tests offline.
"""
