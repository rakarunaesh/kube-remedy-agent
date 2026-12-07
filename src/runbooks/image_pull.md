---
title: "ImagePullBackOff / ErrImagePull"
categories: [image_pull]
---
## Symptoms
Waiting reason ErrImagePull or ImagePullBackOff; events say manifest unknown, not found or unauthorized.
## Check
- `pod_events`: the exact image reference and registry error.
## Usual causes
Nonexistent tag, typo in the image name, missing imagePullSecret, registry rate limit.
## Safe fix
Correct the image reference or pull secret in the manifest. Restarting does not help.
