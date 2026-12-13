"""Tiny HTTP server."""


class App:
    def get(self, path):
        def decorator(fn):
            return fn

        return decorator


app = App()


@app.get("/health")
def health():
    """Liveness probe."""
    return {"status": "ok"}
