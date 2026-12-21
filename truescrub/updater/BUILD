load("@aspect_rules_py//py:defs.bzl", "py_binary", "py_library")

py_library(
    name = "state_parser",
    srcs = ["state_parser.py"],
    deps = ["//truescrub/proto:game_state_py_pb2"],
)

py_library(
    name = "remapper",
    srcs = ["remapper.py"],
    data = ["players.ini"],
)

py_library(
    name = "recalculate",
    srcs = ["recalculate.py"],
    visibility = ["//tests:__pkg__"],
    deps = [
        ":remapper",
        ":state_loader",
        ":state_parser",
        "//truescrub:db",
        "//truescrub:models",
        "//truescrub:rating",
        "//truescrub:seasoncfg",
    ],
)

py_library(
    name = "state_loader",
    srcs = ["state_loader.py"],
    visibility = [
        "//tests:__pkg__",
        "//truescrub:__pkg__",
    ],
    deps = [
        ":state_parser",
        "//truescrub:db",
        "//truescrub:envconfig",
        "//truescrub:seasoncfg",
        "//truescrub/statewriter",
    ],
)

py_library(
    name = "evaluator",
    srcs = ["evaluator.py"],
    deps = [
        ":recalculate",
        "//truescrub:db",
        "//truescrub:matchmaking",
        "//truescrub:models",
    ],
)

py_library(
    name = "updater",
    srcs = [
        "__init__.py",
        "updater.py",
    ],
    visibility = [
        "//tests:__pkg__",
        "//truescrub:__pkg__",
    ],
    deps = [
        ":evaluator",
        ":recalculate",
        ":state_loader",
        "//truescrub:db",
        "//truescrub:queue_consumer",
    ],
)

py_binary(
    name = "updater_main",
    srcs = ["__main__.py"],
    main = "__main__.py",
    deps = [
        ":evaluator",
        ":updater",
    ],
)
