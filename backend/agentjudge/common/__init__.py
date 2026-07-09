"""Layer-neutral utilities shared by both the static (skill) and runtime (engine)
layers. Modules here must depend on neither layer, so either side can import them
without creating a cross-layer dependency."""
