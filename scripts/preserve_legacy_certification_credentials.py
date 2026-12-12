#!/usr/bin/env python3
"""Preserve certificates earned in the unversioned course: read-only dry run by default.

Run after backfill_certification_enrollments.py. Review the dry run, then apply
exactly that plan with --apply --expected-plan-sha256. Apply only inserts
certificate records; it never changes progress, credit or dates. A graduate
cannot switch to an offered course until this has run for them.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402
from app.services.certification_versions import legacy_credentials  # noqa: E402
from app.services.certification_versions.catalog import CourseCatalog, configured_root  # noqa: E402


async def run(args):
    uri = os.environ.get('CERTIFICATION_BACKFILL_MONGO_URL')
    if not uri:
        raise ValueError('Set CERTIFICATION_BACKFILL_MONGO_URL explicitly; the application connection is never reused')
    client = AsyncIOMotorClient(uri, serverSelectionTimeoutMS=5000, appname='certification-legacy-credentials')
    try:
        database = client[args.database]
        if not args.apply:
            report = await legacy_credentials.dry_run(database, max_records=args.max_records)
        else:
            from beanie import init_beanie
            from app.models.certification import (CertificationCredential, CertificationEnrollment,
                                                  CertificationEnrollmentSelection, CertificationProgress)
            from app.services.certification_versions.enrollments import EnrollmentRepository
            await init_beanie(database=database, document_models=[
                CertificationCredential, CertificationEnrollment, CertificationEnrollmentSelection, CertificationProgress])
            root = Path(args.catalog_root) if args.catalog_root else configured_root()
            report = await legacy_credentials.apply(EnrollmentRepository(CourseCatalog(root)), database,
                                                    expected_plan_sha256=args.expected_plan_sha256, max_records=args.max_records)
        print(json.dumps(report, indent=2, sort_keys=True, default=str))
        return 0 if not args.apply or report['complete'] else 3
    finally:
        client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True, help='Explicit authorized database')
    parser.add_argument('--catalog-root', default=None,
                        help='Catalog the learners use; defaults to CERTIFICATION_CATALOG_ROOT or the application catalog')
    parser.add_argument('--max-records', type=int, default=100000)
    parser.add_argument('--apply', action='store_true', help='Preserve the certificates in the reviewed plan')
    parser.add_argument('--expected-plan-sha256', help='plan_sha256 from the reviewed dry run (required with --apply)')
    args = parser.parse_args()
    if args.apply and not args.expected_plan_sha256:
        parser.error('--apply requires --expected-plan-sha256 from a reviewed dry run')
    try:
        return asyncio.run(run(args))
    except Exception as exc:
        # Driver errors can contain hostnames/URIs; do not echo secrets.
        print(f'Preservation failed ({type(exc).__name__}); rerun the dry run to see the current state before retrying.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
