# DINOv3 (planned, phase P4)

Role in the workshop: frozen backbone features (`facebook/dinov3-vits16|vitb16|vitl16-pretrain-
lvd1689m`; `*-sat493m` for aerial imagery) with light classification or linear segmentation heads,
plus embeddings for diverse sample selection, domain distance in applicability checks and drift
monitoring. The workshop source policy can use the public ModelScope mirror for weights gated on
Hugging Face. Backbone fine-tuning is phase two. Not callable yet.
