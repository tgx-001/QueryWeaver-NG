"""Version-aware JSONL dataset loader with precise source diagnostics."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Optional

from pydantic import BaseModel, Field, ValidationError

from .models import SqlTestCase


class DatasetValidationError(ValueError):
    """A dataset error that always identifies source file and line when known."""

    def __init__(self, message: str, *, path: Optional[Path] = None, line: Optional[int] = None):
        location = ""
        if path is not None:
            location = str(path)
            if line is not None:
                location += f":{line}"
        super().__init__(f"{location}: {message}" if location else message)
        self.path = path
        self.line = line


class EvaluationDatasetMetadata(BaseModel):
    """Dataset identity; may come from a ``.meta.json`` sidecar."""

    name: Optional[str] = None
    version: str = "1"
    owner: Optional[str] = None
    source: Optional[str] = None
    description: Optional[str] = None


class EvaluationDataset(BaseModel):
    """Loaded and filtered dataset plus provenance metadata."""

    metadata: EvaluationDatasetMetadata = Field(default_factory=EvaluationDatasetMetadata)
    cases: list[SqlTestCase] = Field(default_factory=list)
    source_path: Optional[str] = None
    skipped_cases: int = 0

    def case_ids(self) -> list[str]:
        """Return stable case IDs in source order."""

        return [case.id for case in self.cases]


class EvaluationDatasetLoader:
    """Load JSONL without silently accepting malformed or duplicate cases."""

    def __init__(self, *, reject_blank_lines: bool = False):
        self.reject_blank_lines = reject_blank_lines

    def load(  # pylint: disable=too-many-locals,too-many-branches
        self,
        path: str | Path,
        *,
        case_ids: Optional[Iterable[str]] = None,
        tags: Optional[Iterable[str]] = None,
        dialect: Optional[str] = None,
        metadata_path: str | Path | None = None,
    ) -> EvaluationDataset:
        source = Path(path)
        if not source.is_file():
            raise DatasetValidationError("dataset file does not exist", path=source)
        metadata = self._load_metadata(source, metadata_path)
        selected_ids = {str(item) for item in case_ids or []}
        selected_tags = {str(item) for item in tags or []}
        all_cases: list[SqlTestCase] = []
        seen: dict[str, int] = {}
        skipped = 0

        try:
            lines = source.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise DatasetValidationError(f"cannot read dataset: {exc}", path=source) from exc

        for line_number, raw_line in enumerate(lines, start=1):
            if not raw_line.strip():
                if self.reject_blank_lines:
                    raise DatasetValidationError("blank line is not allowed", path=source, line=line_number)
                continue
            try:
                payload = json.loads(raw_line)
            except json.JSONDecodeError as exc:
                raise DatasetValidationError(
                    f"invalid JSON: {exc.msg}", path=source, line=line_number,
                ) from exc
            if not isinstance(payload, dict):
                raise DatasetValidationError("each line must be a JSON object", path=source, line=line_number)
            if "_dataset" in payload:
                self._merge_inline_metadata(metadata, payload["_dataset"], source, line_number)
                if len(payload) == 1:
                    continue
                payload = {key: value for key, value in payload.items() if key != "_dataset"}
            try:
                case = SqlTestCase.model_validate(payload)
            except ValidationError as exc:
                details = "; ".join(
                    f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
                    for error in exc.errors()
                )
                raise DatasetValidationError(details, path=source, line=line_number) from exc
            if case.id in seen:
                raise DatasetValidationError(
                    f"duplicate case id {case.id!r}; first seen at line {seen[case.id]}",
                    path=source, line=line_number,
                )
            seen[case.id] = line_number
            if selected_ids and case.id not in selected_ids:
                skipped += 1
                continue
            if selected_tags and not selected_tags.intersection(case.tags):
                skipped += 1
                continue
            if dialect and case.dialect != dialect:
                skipped += 1
                continue
            all_cases.append(case)

        return EvaluationDataset(
            metadata=metadata,
            cases=all_cases,
            source_path=str(source),
            skipped_cases=skipped,
        )

    @staticmethod
    def _load_metadata(source: Path, metadata_path: str | Path | None) -> EvaluationDatasetMetadata:
        sidecar = Path(metadata_path) if metadata_path else Path(f"{source}.meta.json")
        if not sidecar.is_file():
            return EvaluationDatasetMetadata(name=source.stem)
        try:
            payload = json.loads(sidecar.read_text(encoding="utf-8"))
            return EvaluationDatasetMetadata.model_validate(payload)
        except (OSError, json.JSONDecodeError, ValidationError) as exc:
            raise DatasetValidationError(f"invalid metadata sidecar: {exc}", path=sidecar) from exc

    @staticmethod
    def _merge_inline_metadata(
        metadata: EvaluationDatasetMetadata,
        payload: Any,
        source: Path,
        line_number: int,
    ) -> None:
        if not isinstance(payload, dict):
            raise DatasetValidationError("_dataset must be an object", path=source, line=line_number)
        try:
            merged = metadata.model_dump()
            merged.update(payload)
            validated = EvaluationDatasetMetadata.model_validate(merged)
        except ValidationError as exc:
            raise DatasetValidationError(
                f"invalid inline dataset metadata: {exc}", path=source, line=line_number,
            ) from exc
        metadata.__dict__.update(validated.__dict__)

    def load_jsonl(self, path: str | Path, **kwargs: Any) -> EvaluationDataset:
        """Compatibility alias for callers that prefer an explicit format name."""

        return self.load(path, **kwargs)
