load("@rules_helm//helm:defs.bzl", "helm_template")
load("@rules_kustomize//kustomize:kustomize.bzl", "kustomization", "kustomized_resources")

helm_template(
    name = "gateway_helm",
    chart = "@envoy_gateway_chart//:gateway-helm",
    opts = [
        "--name-template=eg",
        "--namespace=envoy-gateway-system",
        "--include-crds",
    ],
)

kustomization(
    name = "dev",
    srcs = [
        "brand.css",
        "gateway.yaml",
        "gatewayclass.yaml",
        "kustomization.yaml",
        "namespace.yaml",
        ":gateway_helm",
    ],
    deps = [
        "//k8s/apps/client",
        "//k8s/apps/truescrub",
    ],
)

kustomized_resources(
    name = "manifests",
    kustomization = ":dev",
    load_restrictor = "None",
)
