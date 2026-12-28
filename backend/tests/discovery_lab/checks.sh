#!/usr/bin/env bash
# Invoke under the isolated backend virtualenv after building the runner and frontend.
set -euo pipefail
cd "$(dirname "$0")/../.."
export PLATFORM_SKIP_DOTENV=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 DJANGO_SETTINGS_MODULE=config.test_settings
export PYTHONPATH=tests
python manage.py test --noinput -v 1 \
  test_discovery_sources \
  test_django_route_discovery \
  test_frontend_transport_discovery \
  test_operation_alignment \
  test_behavior_semantics \
  test_fact_provenance \
  test_discovery_explicit_leads \
  test_route_source_boundaries \
  test_response_helper_proofs \
  test_service_facts \
  test_service_review_preview \
  test_evidence_outcomes \
  test_semantic_discovery \
  test_semantic_mining_entry \
  test_discovery_preservation \
  test_dual_source_mining.PolyglotCrossVerifyAndIdempotencyTests \
  test_dual_source_mining.RepoSourceSecurityTests.test_llm_hallucination_guard_blocks_fake_endpoints \
  test_discovery_index \
  test_discovery_conditions \
  test_discovery_volume \
  test_discovery_review \
  test_discovery_suggestions \
  test_dual_source_mining.RepoSourceSecurityTests.test_scanner_survives_malformed_and_empty_repos \
  test_regen.RegenTest.test_upgrade_triggers_regeneration \
  test_reverse_requirements.ReverseRequirementsTests.test_inventory_links_frontend_backend_and_table \
  test_reverse_requirements.ReverseRequirementsTests.test_chunks_keep_every_line_with_real_numbers \
  test_reverse_requirements.ReverseRequirementsTests.test_generates_fills_gap_and_rejects_fabricated_evidence \
  test_reverse_requirements.ReverseRequirementsTests.test_generation_and_gap_filling_do_not_receive_historical_titles \
  test_reverse_requirements.ReverseRequirementsTests.test_rerun_skips_or_upgrades_existing \
  test_reverse_requirements.ReverseRequirementsTests.test_behavior_claim_without_details_is_not_covered \
  test_reverse_requirements.ReverseRequirementsTests.test_model_failure_writes_nothing \
  test_reverse_requirements.ReverseRequirementsTests.test_never_falls_back_to_platform_source \
  test_reverse_requirements.ReverseRequirementsTests.test_shares_source_config_with_repo_sources \
  test_regen.RegenTest.test_identical_content_not_regenerated \
  test_regen.RegenTest.test_regen_updates_request_data_checks_and_triggers_regression
python tests/real_discovery/test_assessment.py
python tests/discovery_lab/local_apps.py
python tests/discovery_lab/read_only.py
python tests/discovery_lab/runtime_observations.py
python tests/discovery_lab/accept.py "${1:-$(mktemp -d)}"
