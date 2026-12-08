"""Schema registry service managing canonical and dynamic schema fields."""
from typing import Any, Dict, List

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.constants import CANONICAL_FIELD_DEFINITIONS, CANONICAL_FIELD_SET
from app.models.log_format import LogFormat
from app.models.parser_version import ParserVersion
from app.models.schema_field import ParserField, SchemaField
from app.schemas.parser_config import ParserConfig


class SchemaRegistryService:
    """Manages canonical 28-column schema definitions and dynamic attribute field registry."""

    def __init__(self, db: Session):
        self.db = db

    def seed_canonical_fields(self) -> int:
        existing = {
            f.field_name: f
            for f in self.db.scalars(select(SchemaField)).all()
        }
        created = 0
        for item in CANONICAL_FIELD_DEFINITIONS:
            name = str(item["field_name"])
            if name not in existing:
                sf = SchemaField(
                    field_name=name,
                    data_type=str(item["data_type"]),
                    description=str(item["description"]),
                    unit=item["unit"] if item["unit"] is not None else None,  # type: ignore[arg-type]
                    field_category=str(item["field_category"]),
                    is_canonical=True,
                    nullable=bool(item["nullable"]),
                )
                self.db.add(sf)
                created += 1
        if created:
            self.db.commit()
        return created

    def register_parser_fields(
        self,
        parser_version: ParserVersion,
        config: ParserConfig,
        dynamic_examples: Dict[str, List[Any]] | None = None,
    ) -> None:
        """Link canonical and validated dynamic fields to a parser_version."""
        dynamic_examples = dynamic_examples or {}
        existing_fields = {
            f.field_name: f
            for f in self.db.scalars(select(SchemaField)).all()
        }
        existing_links = {
            pf.schema_field_id: pf
            for pf in self.db.scalars(
                select(ParserField).where(ParserField.parser_version_id == parser_version.id)
            ).all()
        }

        # Link mapped canonical fields
        mapped_canonical: set[str] = set()
        for src, tgt in config.field_mappings.items():
            if tgt in CANONICAL_FIELD_SET:
                mapped_canonical.add(tgt)
        for req in config.required_fields:
            tgt = config.field_mappings.get(req, req)
            if tgt in CANONICAL_FIELD_SET:
                mapped_canonical.add(tgt)
            elif req in ("date", "time"):
                mapped_canonical.add("timestamp")
        for sec in config.secondary_patterns:
            if sec.target_field in CANONICAL_FIELD_SET:
                mapped_canonical.add(sec.target_field)
        # Always include core provenance fields
        mapped_canonical.update({"log_id", "dataset", "run_id", "source_file", "line_number", "level", "message", "raw_log", "attributes", "resource_ids"})

        for fname in sorted(mapped_canonical):
            sf = existing_fields.get(fname)
            if not sf:
                continue
            if sf.id not in existing_links:
                self.db.add(
                    ParserField(
                        parser_version_id=parser_version.id,
                        schema_field_id=sf.id,
                        source_field=fname,
                        extraction_rule=None,
                        example_values=[],
                        is_required=fname in config.required_fields,
                    )
                )

        # Register & link dynamic fields
        for dyn in config.new_fields:
            if dyn.name in CANONICAL_FIELD_SET:
                continue
            sf = existing_fields.get(dyn.name)
            if sf is None:
                sf = SchemaField(
                    field_name=dyn.name,
                    data_type=dyn.data_type,
                    description=dyn.description,
                    unit=dyn.unit,
                    field_category=dyn.category,
                    is_canonical=False,
                    nullable=True,
                )
                self.db.add(sf)
                self.db.flush()
                existing_fields[dyn.name] = sf

            if sf.id not in existing_links:
                examples = dynamic_examples.get(dyn.name) or dyn.example_values or []
                self.db.add(
                    ParserField(
                        parser_version_id=parser_version.id,
                        schema_field_id=sf.id,
                        source_field=dyn.source_field,
                        extraction_rule=dyn.pattern or dyn.json_path,
                        example_values=examples[:5],
                        reason=dyn.reason,
                        is_required=False,
                    )
                )
        self.db.commit()

    def list_fields(self, dynamic_only: bool = False) -> List[Dict[str, Any]]:
        stmt = select(SchemaField).options(
            selectinload(SchemaField.parser_fields)
            .selectinload(ParserField.parser_version)
            .selectinload(ParserVersion.log_format)
        )
        if dynamic_only:
            stmt = stmt.where(SchemaField.is_canonical.is_(False))
        stmt = stmt.order_by(SchemaField.is_canonical.desc(), SchemaField.field_name.asc())
        fields = self.db.scalars(stmt).all()

        results: List[Dict[str, Any]] = []
        for sf in fields:
            formats: List[str] = []
            rules: List[Dict[str, Any]] = []
            for pf in sf.parser_fields:
                pv = pf.parser_version
                fmt_name = pv.log_format.name if pv and pv.log_format else "unknown"
                if fmt_name not in formats:
                    formats.append(fmt_name)
                if pf.extraction_rule or not sf.is_canonical:
                    rules.append(
                        {
                            "format_name": fmt_name,
                            "parser_version": pv.version if pv else None,
                            "source_field": pf.source_field,
                            "extraction_rule": pf.extraction_rule,
                            "example_values": pf.example_values,
                            "reason": pf.reason,
                        }
                    )
            results.append(
                {
                    "id": sf.id,
                    "field_name": sf.field_name,
                    "data_type": sf.data_type,
                    "description": sf.description,
                    "unit": sf.unit,
                    "field_category": sf.field_category,
                    "is_canonical": sf.is_canonical,
                    "nullable": sf.nullable,
                    "created_at": sf.created_at,
                    "associated_formats": sorted(formats),
                    "extraction_rules": rules,
                }
            )
        return results
