"""GitHub Projects v2 adapter. Auth stays in gh's credential store / environment."""
import json
import re
import subprocess


def graphql(query, variables=None):
    result = subprocess.run(["gh", "api", "graphql", "--input", "-"],
                            input=json.dumps({"query": query, "variables": variables or {}}),
                            encoding="utf-8", capture_output=True, timeout=45)
    if result.returncode:
        # Never retain arbitrary stderr from an authentication helper.
        raise RuntimeError("GitHub GraphQL failed; check gh auth status and project scope")
    response = json.loads(result.stdout)
    if response.get("errors"):
        raise RuntimeError("GitHub GraphQL returned errors: " + ", ".join(
            str(e.get("type", "API_ERROR")) for e in response["errors"]))
    return response["data"]


def provision(owner, title="MangaGitFlow プリビズ", api=graphql):
    """Reuse the dedicated project by exact title; create only when none exists."""
    cursor, found = None, []
    while True:
        data = api('''query($owner:String!,$cursor:String){user(login:$owner){id projectsV2(first:100,after:$cursor){
          nodes{id title url} pageInfo{hasNextPage endCursor}}}}''', {"owner": owner, "cursor": cursor})
        user = data.get("user")
        if not user:
            raise ValueError("GitHub user not found")
        connection = user["projectsV2"]
        found.extend(p for p in connection["nodes"] if p["title"] == title)
        if not connection["pageInfo"]["hasNextPage"]:
            break
        cursor = connection["pageInfo"]["endCursor"]
    if len(found) > 1:
        raise ValueError("multiple dedicated projects found; select project_id explicitly")
    if found:
        return found[0]
    return api('''mutation($input:CreateProjectV2Input!){createProjectV2(input:$input){projectV2{id title url}}}''',
               {"input": {"ownerId": user["id"], "title": title}})["createProjectV2"]["projectV2"]


class GitHubProjects:
    FIELD_TYPES = {"PRBZ State": "TEXT", "PRBZ Arrived": "NUMBER", "PRBZ Required": "NUMBER",
                   "PRBZ Start": "DATE", "PRBZ Due": "DATE", "PRBZ Detected": "TEXT"}

    def __init__(self, config, api=graphql):
        self.project_id = config["project_id"]
        self.work_id = config["work_id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", self.work_id):
            raise ValueError("work_id must be an ASCII identifier")
        self.api = api

    def connection(self, kind):
        fragment = ("... on ProjectV2Field{id name dataType}" if kind == "fields" else
                    "id content{... on DraftIssue{id title body}}")
        cursor, nodes = None, []
        while True:
            data = self.api('query($id:ID!,$cursor:String){node(id:$id){... on ProjectV2{'
                            + kind + '(first:100,after:$cursor){nodes{' + fragment
                            + '} pageInfo{hasNextPage endCursor}}}}}',
                            {"id": self.project_id, "cursor": cursor})
            project = data.get("node")
            if not project or kind not in project:
                raise RuntimeError("Project missing or inaccessible")
            connection = project[kind]
            nodes.extend(connection["nodes"])
            if not connection["pageInfo"]["hasNextPage"]:
                return nodes
            cursor = connection["pageInfo"]["endCursor"]

    def fields(self):
        fields = {f["name"]: f for f in self.connection("fields") if f.get("name")}
        for name, data_type in self.FIELD_TYPES.items():
            if name in fields:
                if fields[name]["dataType"] != data_type:
                    raise ValueError(f"Project field type mismatch: {name}")
                continue
            value = self.api('''mutation($input:CreateProjectV2FieldInput!){createProjectV2Field(input:$input){
              projectV2Field{... on ProjectV2Field{id name dataType}}}}''',
                             {"input": {"projectId": self.project_id, "name": name, "dataType": data_type}})
            fields[name] = value["createProjectV2Field"]["projectV2Field"]
        return fields

    def sync(self, payload):
        fields = self.fields()
        items = self.connection("items")
        seen = set()
        for row in payload["panels"]:
            pid = row["panel_id"]
            if not re.fullmatch(r"p[0-9]{3}_[0-9]{2}", pid) or pid in seen:
                raise ValueError("invalid/duplicate panel_id")
            seen.add(pid)
            marker = f"<!-- manga-prbz:{self.work_id}:{pid} -->"
            end = "<!-- /manga-prbz -->"
            block = "\n".join([marker, f'作品: {row["work"]}', f'コマ: {pid}',
                                f'状態: {row["status"]}', f'到着: {row["arrived_count"]}/{row["required_count"]}',
                                f'原本検収: {row.get("inspection_status", row["status"])}',
                                f'参照コピー: {row.get("normalization", {}).get("status", "未使用")}',
                                '参照キャンバス: ' + ('×'.join(map(str, row.get("normalization", {}).get("canvas", []))) or "未使用"),
                                '不足: ' + (", ".join(row["missing"]) or "なし"),
                                '検収: ' + ("; ".join(row["errors"]) or "形式・サイズ検収済み/待機"),
                                f'開始: {row.get("start") or "未設定"}', f'期限: {row.get("due") or "未設定"}',
                                f'最終検知: {row.get("last_detected_at") or "未検知"}', end])
            matches = [i for i in items if i.get("content") and marker in (i["content"].get("body") or "")]
            if len(matches) > 1:
                raise RuntimeError(f"duplicate remote items for {pid}; resolve manually")
            title = f'{pid} {row["title"]}'
            if matches:
                item = matches[0]
                content = item["content"]
                body = content["body"]
                start, finish = body.index(marker), body.find(end, body.index(marker))
                if finish < 0:
                    raise RuntimeError(f"managed section damaged: {pid}")
                body = body[:start] + block + body[finish + len(end):]
                if body != content["body"] or title != content["title"]:
                    self.api('''mutation($input:UpdateProjectV2DraftIssueInput!){updateProjectV2DraftIssue(input:$input){draftIssue{id}}}''',
                             {"input": {"draftIssueId": content["id"], "title": title, "body": body}})
            else:
                data = self.api('''mutation($input:AddProjectV2DraftIssueInput!){addProjectV2DraftIssue(input:$input){
                  projectItem{id content{... on DraftIssue{id title body}}}}}''',
                                {"input": {"projectId": self.project_id, "title": title, "body": block}})
                item = data["addProjectV2DraftIssue"]["projectItem"]
                items.append(item)
            values = {"PRBZ State": row["status"], "PRBZ Arrived": row["arrived_count"],
                      "PRBZ Required": row["required_count"], "PRBZ Start": row.get("start"),
                      "PRBZ Due": row.get("due"), "PRBZ Detected": row.get("last_detected_at")}
            for name, value in values.items():
                entry = {"projectId": self.project_id, "itemId": item["id"], "fieldId": fields[name]["id"]}
                if value is None:
                    self.api('''mutation($input:ClearProjectV2ItemFieldValueInput!){clearProjectV2ItemFieldValue(input:$input){projectV2Item{id}}}''',
                             {"input": entry})
                else:
                    key = {"TEXT": "text", "NUMBER": "number", "DATE": "date"}[self.FIELD_TYPES[name]]
                    self.api('''mutation($input:UpdateProjectV2ItemFieldValueInput!){updateProjectV2ItemFieldValue(input:$input){projectV2Item{id}}}''',
                             {"input": {**entry, "value": {key: value}}})
