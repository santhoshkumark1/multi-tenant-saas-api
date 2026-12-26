def test_project_and_task_lifecycle(two_tenants):
    a, _ = two_tenants
    p = a("POST", "/projects", json={"name": "Q1 audit"}).json()
    t = a("POST", f"/projects/{p['id']}/tasks", json={"title": "collect receipts"}).json()
    assert a("PATCH", f"/tasks/{t['id']}", json={"status": "done"}).json()["status"] == "done"
    assert [x["title"] for x in a("GET", f"/projects/{p['id']}/tasks").json()] == ["collect receipts"]
    assert a("PATCH", f"/projects/{p['id']}", json={"description": "finance"}).json()["description"] == "finance"
    assert a("DELETE", f"/projects/{p['id']}").status_code == 204
    assert a("GET", f"/tasks/{t['id']}").status_code == 404  # cascaded with its project


def test_validation_and_conflicts(two_tenants):
    a, _ = two_tenants
    assert a("POST", "/projects", json={"name": ""}).status_code == 422
    assert a("POST", "/projects", json={"name": "Website relaunch"}).status_code == 409
    assert a("PATCH", f"/tasks/{a.task['id']}", json={"status": "blocked"}).status_code == 422


def test_pagination(two_tenants):
    a, _ = two_tenants
    for i in range(5):
        a("POST", "/projects", json={"name": f"p{i}"})
    page = a("GET", "/projects?limit=2&offset=1").json()
    assert [p["name"] for p in page] == ["p0", "p1"]


def test_cli_creates_tenant(tmp_path, capsys):
    from saas.__main__ import main
    assert main(["--db", str(tmp_path / "t.db"), "create-tenant", "Copperleaf Studio"]) == 0
    assert "trl_" in capsys.readouterr().out
