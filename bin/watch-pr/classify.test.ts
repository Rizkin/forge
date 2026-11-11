import { expect, test } from "bun:test";
import { classifyFailure, permissionFor } from "./github.ts";

const actions = ["gh", "api", "repos/o/r/actions/runs?head_sha=x"];

test("403 'Resource not accessible' is permanent and names the permission", () => {
  const f = classifyFailure(actions, 1, "gh: Resource not accessible by personal access token (HTTP 403)");
  expect(f.retryable).toBe(false);
  expect(f.kind).toBe("permanent");
  expect(f.kind === "permanent" && f.permission).toBe("Actions: Read");
});

test.each(["HTTP 401", "HTTP 404", "Bad credentials", "Not Found (HTTP 404)"])("%s is permanent", (msg) => {
  expect(classifyFailure(actions, 1, `gh: ${msg}`).retryable).toBe(false);
});

test.each([
  "HTTP 502 Bad Gateway",
  "HTTP 503",
  "dial tcp: i/o timeout",
  "connection reset by peer",
  "HTTP 403: API rate limit exceeded",
  "HTTP 403: You have exceeded a secondary rate limit",
])("%s is transient", (msg) => {
  const f = classifyFailure(actions, 1, `gh: ${msg}`);
  expect(f.retryable).toBe(true);
  expect(f.kind).toBe("command-exit");
});

test("permission names per endpoint", () => {
  expect(permissionFor("gh api repos/o/r/commits/abc/status")).toBe("Commit statuses: Read");
  expect(permissionFor("gh api repos/o/r/commits/abc/check-runs")).toBe("Checks: Read");
  expect(permissionFor("gh pr view 2 --json x")).toBe("Pull requests: Read");
});
