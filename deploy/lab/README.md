# Lab fault injection

Disposable faults for evaluating the agent. Everything lives in the `boutique-lab` namespace
(never `boutique-app`) and carries `kubeops.io/lab=true` and `kubeops.io/fault=<id>`.

    kubectl --context <lab> apply -f deploy/k8s/lab-namespace.yaml
    export KUBE_CONTEXT=<lab-context>      # required; scripts refuse to run without it
    deploy/lab/inject.sh pod-01            # one fault
    deploy/lab/inject.sh all               # every fault including the ok-01 control
    deploy/lab/cleanup.sh                  # delete all labelled objects in boutique-lab

| id | fault | expected root cause |
|----|-------|---------------------|
| pod-01 | container exits 1 | CrashLoopBackOff, app crash |
| pod-02 | 8Mi memory limit | OOMKilled |
| pod-03 | nonexistent image tag | ImagePullBackOff |
| net-01 | Service selector typo | no endpoints |
| net-02 | wrong targetPort | connection refused via Service |
| sto-01 | PVC with missing StorageClass | PVC Pending, pod Pending |
| cfg-01 | missing ConfigMap volume | FailedMount |
| sch-01 | unsatisfiable nodeSelector | FailedScheduling |
| dep-01 | failing readiness probe | never Ready |
| ok-01 | healthy control | none |
