"""Idempotent database seeding for canonical schema fields and built-in parsers."""
from sqlalchemy.orm import Session

from app.parsers.builtin.configs import get_builtin_parser_configs
from app.schemas.parser_config import ValidationReport
from app.services.parser_registry.service import ParserRegistryService
from app.services.schema_registry.service import SchemaRegistryService


def seed_registry(db: Session) -> dict:
    """Seed the 28 canonical schema fields and all built-in parsers idempotently."""
    schema_svc = SchemaRegistryService(db)
    canonical_created = schema_svc.seed_canonical_fields()

    parser_svc = ParserRegistryService(db)
    parsers_created = 0
    for cfg in get_builtin_parser_configs():
        report = ValidationReport(
            tested_sample_count=0,
            passed_sample_count=0,
            validation_score=1.0,
            accepted=True,
            threshold=0.95,
            warnings=["Built-in reference parser registered at startup"],
        )
        _, created = parser_svc.register_parser(
            config=cfg,
            validation_report=report,
            generation_source="builtin",
            status="active",
        )
        if created:
            parsers_created += 1

    return {
        "canonical_fields_created": canonical_created,
        "builtin_parsers_created": parsers_created,
    }
