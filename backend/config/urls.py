from django.contrib import admin
from django.urls import path
from apps.projects import views as project_views
from apps.requirements_mgmt import views as req_views
from apps.testcases import views as case_views
from apps.traceability import views as trace_views
from apps.codegen import views as code_views
from apps.defects import views as defect_views
from apps.executions import views as exec_views
from apps.perf import views as perf_views
from apps.secscan import views as secscan_views
from apps.chaos import views as chaos_views
from apps.pipeline import views as pipeline_views
from apps.elements import views as element_views
from apps.core import auth_views as core_auth
from apps.core import assistant_views as core_assistant
from apps.core import audit_views as core_audit
from apps.core import ai_views as core_ai

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/projects/", project_views.projects),
    path("api/health/", project_views.health),
    path("api/auth/setup", core_auth.setup_view),
    path("api/assistant/chat", core_assistant.assistant_chat_view),
    path("api/auth/login", core_auth.login_view),
    path("api/auth/logout", core_auth.logout_view),
    path("api/auth/me", core_auth.me_view),
    path("api/auth/users", core_auth.users_view),
    path("api/projects/<int:project_id>/report/", exec_views.project_report_view),
    path("api/projects/<int:project_id>/perf-runs", perf_views.perf_runs_view),
    path("api/projects/<int:project_id>/security-runs", secscan_views.security_runs_view),
    path("api/projects/<int:project_id>/security-baseline", secscan_views.security_baseline_view),
    path("api/security-runs/<int:run_id>/ai-analyze", secscan_views.security_run_ai_analyze_view),
    path("api/projects/<int:project_id>/chaos-runs", chaos_views.chaos_runs_view),
    path("api/projects/<int:project_id>/pipeline-runs", pipeline_views.pipeline_runs_view),
    path("api/pipeline-runs/<int:run_id>", pipeline_views.pipeline_run_detail),
    path("api/pipeline-runs/<int:run_id>/report", pipeline_views.pipeline_report_view),
    path("api/projects/<int:project_id>/supervisor/brief", pipeline_views.supervisor_brief_view),
    path("api/projects/<int:project_id>/supervisor/briefs", pipeline_views.supervisor_briefs_view),
    path("api/projects/<int:project_id>/requirements/import", req_views.import_document),
    path("api/projects/<int:project_id>/requirements/", req_views.create_requirement_view),
    path("api/requirements/<int:req_id>/", req_views.requirement_detail),
    path("api/requirements/<int:req_id>/upgrade", req_views.upgrade_requirement_view),
    path("api/projects/<int:project_id>/testcases/", case_views.create_testcase_view),
    path("api/projects/<int:project_id>/coverage-jobs", case_views.coverage_jobs_view),
    path("api/coverage-jobs/<int:job_id>", case_views.coverage_job_detail),
    path("api/coverage-jobs/<int:job_id>/cancel", case_views.coverage_job_cancel),
    path("api/projects/<int:project_id>/testdata/", case_views.generate_testdata_view),
    path("api/projects/<int:project_id>/testdata/cleanup", case_views.cleanup_testdata_view),
    path("api/testdata/<int:batch_id>/", case_views.testdata_batch_detail),
    path("api/testcases/<int:case_id>/", case_views.testcase_detail),
    path("api/testcases/<int:case_id>/generate-code", code_views.generate_code_view),
    path("api/testcases/<int:case_id>/run", exec_views.run_testcase_view),
    path("api/executions/results/<int:result_id>/trace", exec_views.result_trace_view),
    path("api/executions/results/<int:result_id>/ai-attribute", exec_views.ai_attribute_view),
    path("api/code/<int:artifact_id>/", code_views.code_detail),
    path("api/code/<int:artifact_id>/save", code_views.save_code_view),
    path("api/code/<int:artifact_id>/restore", code_views.restore_code_view),
    path("api/code/<int:artifact_id>/debug", code_views.debug_code_view),
    path("api/projects/<int:project_id>/traceability", trace_views.traceability_matrix),
    path("api/projects/<int:project_id>/traceability/export", trace_views.traceability_export),
    path("api/projects/<int:project_id>/security-baseline/ignore", secscan_views.ignore_findings_view),
    path("api/scheduler/status", exec_views.scheduler_status_view),
    path("api/audit-logs", core_audit.list_audit_logs),
    path("api/requirements/<int:req_id>/ai-cases", core_ai.ai_cases_view),
    path("api/defects/<int:defect_id>/ai-triage", core_ai.ai_triage_view),
    path("api/projects/<int:project_id>/ai-coverage-plan", core_ai.ai_coverage_plan_view),
    path("api/projects/<int:project_id>/knowledge", project_views.knowledge_view),
    path("api/projects/<int:project_id>/knowledge/rebuild", project_views.knowledge_view),
    path("api/projects/<int:project_id>/knowledge/search", project_views.knowledge_search_view),
    path("api/projects/<int:project_id>/knowledge/versions", project_views.knowledge_versions_view),
    path("api/projects/<int:project_id>/discover/", project_views.discover_interfaces),
    path("api/projects/<int:project_id>/api-contract", project_views.api_contract_view),
    path("api/projects/<int:project_id>/api-fuzz", project_views.api_fuzz_view),
    path("api/projects/<int:project_id>/api-fuzz/<int:run_id>/cancel", project_views.cancel_api_fuzz_view),
    path("api/projects/<int:project_id>/env-recipes", project_views.env_recipes_view),
    path("api/env-recipes/<int:recipe_id>/<str:action>", project_views.env_recipe_action_view),
    path("api/projects/<int:project_id>/discover/generate-cases", project_views.generate_cases_from_apis),
    path("api/projects/<int:project_id>/discover/postman", project_views.import_postman_view),
    path("api/projects/<int:project_id>/security/scan", project_views.security_scan_view),
    path("api/projects/<int:project_id>/environments/check", project_views.environment_check),
    path("api/projects/<int:project_id>/environments/provision", project_views.provision_view),
    path("api/requirements/<int:req_id>/generate-cases", req_views.generate_cases_view),
    path("api/projects/<int:project_id>/plans/", exec_views.create_plan_view),
    path("api/plans/<int:plan_id>/run", exec_views.run_plan_view),
    path("api/plans/<int:plan_id>/schedule", exec_views.set_plan_schedule_view),
    path("api/defects/<int:defect_id>/submit-external", defect_views.submit_external_view),
    path("api/defects/<int:defect_id>/fix-suggestion", defect_views.refresh_fix_suggestion_view),
    path("api/defects/<int:defect_id>/", defect_views.defect_detail),
    path("api/projects/<int:project_id>/defects/", defect_views.list_project_defects),
    path("api/defects/<int:defect_id>/assign", defect_views.assign_defect_view),
    path("api/defects/<int:defect_id>/status", defect_views.change_status_view),
    path("api/assets/elements/sync", element_views.sync_elements),
    path("api/projects/<int:project_id>/elements/", element_views.list_elements),
    path("api/projects/<int:project_id>/elements/generate-case", element_views.generate_case_from_elements),
    path("api/projects/<int:project_id>/elements/pages/<int:page_id>/delete", element_views.delete_page_view),
    path("api/projects/<int:project_id>/elements/pages/<int:page_id>/screenshot", element_views.page_screenshot),
    path("api/projects/<int:project_id>/elements/navigation/delete-all", element_views.delete_navigation_elements),
    path("api/projects/<int:project_id>/elements/delete-all", element_views.delete_all_elements),
    path("api/projects/<int:project_id>/elements/crawl", element_views.crawl_view),
    path("api/projects/<int:project_id>/elements/crawl/<int:job_id>", element_views.crawl_job_view),
    path("api/projects/<int:project_id>/elements/crawl/<int:job_id>/stream", element_views.crawl_stream_view),
    path("api/projects/<int:project_id>/elements/crawl/<int:job_id>/cancel", element_views.crawl_cancel_view),
]
