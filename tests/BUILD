load("@aspect_rules_py//py:defs.bzl", "py_library", "py_test")

py_library(
    name = "db_test_utils",
    srcs = [
        "__init__.py",
        "db_test_utils.py",
    ],
    data = ["sample_seasons.toml"],
    deps = [
        "//truescrub:db",
        "//truescrub:models",
        "//truescrub/updater",
    ],
)

py_test(
    name = "test_matchmaking",
    srcs = ["test_matchmaking.py"],
    deps = [
        "//truescrub:matchmaking",
        "//truescrub:models",
        "@pypi//pytest",
        "@pypi//trueskill",
    ],
)

py_test(
    name = "test_models",
    srcs = ["test_models.py"],
    deps = [
        "//truescrub:models",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_state_parsing",
    srcs = ["test_state_parsing.py"],
    deps = [
        "//truescrub/statewriter:state_parsing",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_state_serialization",
    srcs = ["test_state_serialization.py"],
    data = ["sample_game_states.json"],
    deps = [
        "//truescrub/statewriter:state_parsing",
        "//truescrub/statewriter:state_serialization",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_riegeli_facts",
    srcs = ["test_riegeli_facts.py"],
    deps = [
        "//truescrub/proto:game_state_py_pb2",
        "@pypi//pytest",
        "@riegeli//python/riegeli",
    ],
)

py_test(
    name = "test_segmented_log",
    srcs = ["test_segmented_log.py"],
    deps = [
        "//truescrub/statewriter",
        "//truescrub/statewriter:segmented_log",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_state_writer",
    srcs = ["test_state_writer.py"],
    deps = [
        ":db_test_utils",
        "//truescrub/statewriter",
        "//truescrub/statewriter:segmented_log",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_highlights",
    srcs = ["test_highlights.py"],
    deps = [
        ":db_test_utils",
        "//proto:common_py_pb2",
        "//proto:highlights_service_py_pb2_grpc",
        "//truescrub:db",
        "//truescrub:highlights",
        "//truescrub:models",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_accolades",
    srcs = ["test_accolades.py"],
    deps = [
        "//truescrub:accolades",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_state_parser",
    srcs = ["test_state_parser.py"],
    deps = [
        "//truescrub/statewriter",
        "//truescrub/updater",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_rating",
    srcs = ["test_rating.py"],
    deps = [
        "//truescrub:models",
        "//truescrub:rating",
        "@pypi//pytest",
        "@pypi//trueskill",
    ],
)

py_test(
    name = "test_recalculate",
    srcs = ["test_recalculate.py"],
    deps = [
        "//truescrub:models",
        "//truescrub/updater",
        "@pypi//pytest",
        "@pypi//trueskill",
    ],
)

py_test(
    name = "test_rpc",
    srcs = ["test_rpc.py"],
    deps = [
        "//truescrub:rpc",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_riegeli_loader",
    srcs = ["test_riegeli_loader.py"],
    deps = [
        ":db_test_utils",
        "//truescrub/proto:game_state_py_pb2",
        "//truescrub/statewriter",
        "//truescrub/statewriter:state_parsing",
        "//truescrub/tools:surgery",
        "//truescrub/updater:recalculate",
        "//truescrub/updater:state_loader",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_log_translator",
    srcs = ["test_log_translator.py"],
    deps = [
        ":db_test_utils",
        "//truescrub:db",
        "//truescrub/statewriter:segmented_log",
        "//truescrub/tools:log_translator",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_segmented_log_locking",
    srcs = ["test_segmented_log_locking.py"],
    deps = [
        "//truescrub/proto:game_state_py_pb2",
        "//truescrub/statewriter",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_segmented_log_dir",
    srcs = ["test_segmented_log_dir.py"],
    deps = [
        "//truescrub/proto:game_state_py_pb2",
        "//truescrub/statewriter",
        "//truescrub/statewriter:segmented_log",
        "//truescrub/statewriter:state_parsing",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_integration_real_data",
    srcs = ["test_integration_real_data.py"],
    data = [
        "real_game_states_fixture.json",
        "sample_seasons.toml",
    ],
    deps = [
        ":db_test_utils",
        "//proto:highlights_service_py_pb2_grpc",
        "//proto:leaderboard_service_py_pb2_grpc",
        "//proto:profile_service_py_pb2_grpc",
        "//proto:season_service_py_pb2_grpc",
        "//truescrub:application",
        "//truescrub:db",
        "//truescrub:highlights",
        "//truescrub:models",
        "//truescrub:rpc",
        "//truescrub/statewriter",
        "//truescrub/updater",
        "//truescrub/updater:recalculate",
        "//truescrub/updater:state_loader",
        "@pypi//grpcio",
        "@pypi//grpcio_reflection",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_teameval",
    srcs = ["test_teameval.py"],
    deps = [
        "//truescrub/tools:teameval_lib",
        "@pypi//pytest",
        "@pypi//trueskill",
    ],
)

py_test(
    name = "test_integration",
    srcs = ["test_integration.py"],
    deps = [
        "//truescrub:matchmaking",
        "//truescrub:models",
        "//truescrub/updater:recalculate",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_seasoncfg",
    srcs = ["test_seasoncfg.py"],
    data = ["sample_seasons.toml"],
    deps = [
        "//truescrub:seasoncfg",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_highlights_service",
    srcs = ["test_highlights_service.py"],
    deps = [
        ":db_test_utils",
        "//proto:common_py_pb2",
        "//proto:highlights_service_py_pb2_grpc",
        "//proto:season_service_py_pb2_grpc",
        "//truescrub:errors",
        "//truescrub:rpc",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_config_service",
    srcs = ["test_config_service.py"],
    deps = [
        "//proto:config_service_py_pb2_grpc",
        "//truescrub:envconfig",
        "//truescrub:rpc",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_matchmaking_service",
    srcs = ["test_matchmaking_service.py"],
    deps = [
        ":db_test_utils",
        "//proto:common_py_pb2",
        "//proto:matchmaking_service_py_pb2_grpc",
        "//proto:season_service_py_pb2_grpc",
        "//truescrub:errors",
        "//truescrub:models",
        "//truescrub:rpc",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_leaderboard_service",
    srcs = ["test_leaderboard_service.py"],
    deps = [
        ":db_test_utils",
        "//proto:common_py_pb2",
        "//proto:leaderboard_service_py_pb2_grpc",
        "//truescrub:models",
        "//truescrub:rpc",
        "@pypi//grpcio",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_profile_service",
    srcs = ["test_profile_service.py"],
    deps = [
        ":db_test_utils",
        "//proto:common_py_pb2",
        "//proto:profile_service_py_pb2_grpc",
        "//truescrub:rpc",
        "@pypi//grpcio",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_match_days",
    srcs = ["test_match_days.py"],
    deps = [
        ":db_test_utils",
        "//truescrub:db",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_game_state_progress",
    srcs = ["test_game_state_progress.py"],
    deps = [
        "//truescrub:db",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_gsi_http_service",
    srcs = ["test_gsi_http_service.py"],
    deps = [
        "//truescrub:application",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_application",
    srcs = ["test_application.py"],
    deps = [
        "//truescrub:application",
        "//truescrub/updater:state_loader",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_season_service",
    srcs = ["test_season_service.py"],
    deps = [
        ":db_test_utils",
        "//proto:season_service_py_pb2_grpc",
        "//truescrub:rpc",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_diagnostics_db",
    srcs = ["test_diagnostics_db.py"],
    deps = [
        "//truescrub:db",
        "//truescrub:models",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_state_summaries",
    srcs = ["test_state_summaries.py"],
    deps = [
        "//truescrub:db",
        "//truescrub/proto:game_state_py_pb2",
        "//truescrub/statewriter",
        "//truescrub/statewriter:state_parsing",
        "//truescrub/updater:state_loader",
        "@pypi//pytest",
    ],
)

py_test(
    name = "test_diagnostics_service",
    srcs = ["test_diagnostics_service.py"],
    deps = [
        ":db_test_utils",
        "//proto:diagnostics_service_py_pb2",
        "//truescrub:db",
        "//truescrub:interceptors",
        "//truescrub:models",
        "//truescrub:rpc",
        "@pypi//pytest",
    ],
)
