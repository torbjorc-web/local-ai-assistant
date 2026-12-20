from pathlib import Path

from src.services.job_network import create_job_search_service, readonly_network_enabled
from src.services.job_readonly_reader import ReadOnlyJobPageReader
from src.tools.job_agent_tool import (
    JOB_ADD_CANDIDATE_TOOL_NAME,
    JOB_EVALUATE_TOOL_NAME,
    JOB_FIND_ADVERTISEMENT_TOOL_NAME,
    JOB_FIND_EXISTING_TOOL_NAME,
    JOB_GET_CANDIDATE_PROFILE_TOOL_NAME,
    JOB_GET_ACTION_QUEUE_TOOL_NAME,
    JOB_MARK_AS_APPLIED_TOOL_NAME,
    JOB_VERIFY_ADVERTISEMENT_TOOL_NAME,
    create_job_add_candidate_tool,
    create_job_evaluate_tool,
    create_job_find_advertisement_tool,
    create_job_find_existing_tool,
    create_job_get_candidate_profile_tool,
    create_job_get_action_queue_tool,
    create_job_mark_as_applied_tool,
    create_job_verify_advertisement_tool,
)
from src.tools.ego_browser_tool import (
    EGO_READ_PAGE_TOOL_NAME,
    ego_read_page,
    register_ego_browser_tools,
)
from src.tools.project_git_tool import (
    PROJECT_GIT_DIFF_TOOL_NAME,
    PROJECT_GIT_STATUS_TOOL_NAME,
    ProjectGitError,
    create_project_git_diff_tool,
    create_project_git_status_tool,
)
from src.tools.project_command_tool import (
    PROJECT_RUN_TESTS_TOOL_NAME,
    create_project_run_tests_tool,
)
from src.tools.project_file_tool import (
    PROJECT_LIST_FILES_TOOL_NAME,
    PROJECT_READ_FILE_TOOL_NAME,
    PROJECT_SEARCH_CODE_TOOL_NAME,
    create_project_list_files_tool,
    create_project_read_file_tool,
    create_project_search_code_tool,
)
from src.tools.web_search_tool import (
    WEB_SEARCH_TOOL_NAME,
    create_web_search_tool,
)
from src.tools.registry import (
    ToolAlreadyRegisteredError,
    ToolArgumentsError,
    ToolDefinition,
    ToolNotFoundError,
    ToolRegistry,
    ToolRegistryError,
)


def create_default_tool_registry(
    project_root: Path | None = None,
) -> ToolRegistry:
    registry = ToolRegistry()
    register_ego_browser_tools(registry)

    if project_root is not None:
        registry.register(
            create_project_list_files_tool(
                project_root
            )
        )
        registry.register(
            create_project_read_file_tool(
                project_root
            )
        )
        registry.register(
            create_project_search_code_tool(
                project_root
            )
        )
        registry.register(
            create_project_git_status_tool(
                project_root
            )
        )
        registry.register(
            create_project_git_diff_tool(
                project_root
            )
        )
        registry.register(
            create_project_run_tests_tool(
                project_root
            )
        )

    return registry


def create_job_agent_tool_registry(
    db_path: Path,
    search_service=None,
) -> ToolRegistry:
    registry = ToolRegistry()
    readonly_network = readonly_network_enabled()
    if search_service is None and readonly_network:
        search_service = create_job_search_service(max_results=10)

    async def job_read_page(url, full_page=False, task_name="Local AI browser read"):
        page = await ReadOnlyJobPageReader().read_page(
            url, full_page=full_page, task_name=task_name
        )
        return {
            "task_space_id": page.task_space_id,
            "page": page.page,
            "title": page.title,
            "url": page.url,
            "snapshot": page.snapshot,
        }

    registry.register(
        create_job_evaluate_tool(
            db_path=db_path,
        )
    )

    registry.register(
        create_job_find_existing_tool(
            db_path=db_path,
        )
    )

    registry.register(
        create_job_mark_as_applied_tool(
            db_path=db_path,
        )
    )

    registry.register(
        create_job_add_candidate_tool(
            db_path=db_path,
        )
    )

    registry.register(
        create_job_get_action_queue_tool(
            db_path=db_path,
        )
    )

    registry.register(
        create_job_get_candidate_profile_tool()
    )

    registry.register(
        create_job_find_advertisement_tool(
            search_service=search_service,
        )
    )

    registry.register(
        create_job_verify_advertisement_tool()
    )

    registry.register(
        create_web_search_tool(
            search_service=search_service,
        )
    )

    if readonly_network:
        register_ego_browser_tools(registry, handler=job_read_page)
    else:
        register_ego_browser_tools(registry)

    return registry


__all__ = [
    "EGO_READ_PAGE_TOOL_NAME",
    "JOB_ADD_CANDIDATE_TOOL_NAME",
    "JOB_EVALUATE_TOOL_NAME",
    "JOB_FIND_ADVERTISEMENT_TOOL_NAME",
    "JOB_FIND_EXISTING_TOOL_NAME",
    "JOB_GET_CANDIDATE_PROFILE_TOOL_NAME",
    "JOB_GET_ACTION_QUEUE_TOOL_NAME",
    "JOB_MARK_AS_APPLIED_TOOL_NAME",
    "JOB_VERIFY_ADVERTISEMENT_TOOL_NAME",
    "PROJECT_GIT_DIFF_TOOL_NAME",
    "PROJECT_GIT_STATUS_TOOL_NAME",
    "PROJECT_LIST_FILES_TOOL_NAME",
    "PROJECT_READ_FILE_TOOL_NAME",
    "PROJECT_RUN_TESTS_TOOL_NAME",
    "PROJECT_SEARCH_CODE_TOOL_NAME",
    "ProjectGitError",
    "ToolAlreadyRegisteredError",
    "ToolArgumentsError",
    "ToolDefinition",
    "ToolNotFoundError",
    "ToolRegistry",
    "ToolRegistryError",
    "WEB_SEARCH_TOOL_NAME",
    "create_default_tool_registry",
    "create_job_agent_tool_registry",
    "create_job_add_candidate_tool",
    "create_job_evaluate_tool",
    "create_job_find_advertisement_tool",
    "create_job_find_existing_tool",
    "create_job_get_action_queue_tool",
    "create_job_mark_as_applied_tool",
    "create_job_verify_advertisement_tool",
    "create_project_git_diff_tool",
    "create_project_git_status_tool",
    "create_project_list_files_tool",
    "create_project_read_file_tool",
    "create_project_run_tests_tool",
    "create_project_search_code_tool",
    "create_web_search_tool",
    "ego_read_page",
    "register_ego_browser_tools",
]
