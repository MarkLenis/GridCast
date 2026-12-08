"""Azure Static Web Apps managed function: GET /api/{*path} -> the GridCast API."""

import azure.functions as func
from proxy import forward, split_query

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)


@app.route(route="{*path}", methods=["GET", "HEAD"])
def api(req: func.HttpRequest) -> func.HttpResponse:
    answer = forward(req.route_params.get("path", ""), split_query(req.url))
    body = b"" if req.method == "HEAD" else answer.body
    return func.HttpResponse(body, status_code=answer.status, headers=answer.headers)
