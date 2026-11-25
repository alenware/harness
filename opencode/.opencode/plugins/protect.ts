import path from "node:path"

// Second-layer protection plugin for opencode v2.
// Export a plain object without importing "@opencode/plugin", because opencode
// v2.0.5 silently skips local plugins whose external imports cannot be resolved.
const PROTECTED_EDIT_GLOBS: string[] = __PROTECTED_EDIT_GLOBS__

const EDIT_TOOLS = new Set(["edit", "write", "patch", "multiedit", "apply_patch"])
const PATH_KEYS = ["path", "filePath", "file", "target"]

function globToRegex(pattern: string): RegExp {
  const normalized = pattern.replaceAll("\\", "/")
  let regex = "^"
  let i = 0
  while (i < normalized.length) {
    const ch = normalized[i]
    if (ch === "*") {
      if (normalized[i + 1] === "*") {
        if (normalized[i + 2] === "/") {
          regex += "(?:.*/)?"
          i += 3
          continue
        }
        regex += ".*"
        i += 2
        continue
      }
      regex += "[^/]*"
      i += 1
      continue
    }
    if (ch === "?") {
      regex += "[^/]"
      i += 1
      continue
    }
    if ("\\^$.|+()[]{}".includes(ch)) {
      regex += "\\" + ch
    } else {
      regex += ch
    }
    i += 1
  }
  regex += "$"
  return new RegExp(regex)
}

const PROTECTED_PATTERNS = PROTECTED_EDIT_GLOBS.map((glob) => ({
  glob,
  regex: globToRegex(glob),
}))

function extractPaths(input: unknown): string[] {
  if (!input || typeof input !== "object") {
    return []
  }
  const obj = input as Record<string, unknown>
  const found: string[] = []
  for (const key of PATH_KEYS) {
    const val = obj[key]
    if (typeof val === "string" && val.length > 0) {
      found.push(val)
    }
  }
  return found
}

function relativeToRoot(root: string, candidate: string): string | null {
  const resolvedRoot = path.resolve(root)
  const resolvedTarget = path.resolve(resolvedRoot, candidate)
  const rel = path.relative(resolvedRoot, resolvedTarget)
  if (rel.startsWith("..") || path.isAbsolute(rel)) {
    return null
  }
  return rel.split(path.sep).join("/")
}

export default {
  id: "harness-protect",
  async setup(ctx: any) {
    const workspaceRoot =
      typeof ctx?.location?.directory === "string" && ctx.location.directory.length > 0
        ? ctx.location.directory
        : process.cwd()

    ctx.tool.hook("execute.before", (e: any) => {
      const tool = typeof e?.tool === "string" ? e.tool : ""
      const paths = extractPaths(e?.input)
      for (const rawPath of paths) {
        const rel = relativeToRoot(workspaceRoot, rawPath)
        if (rel === null) {
          throw new Error(`Access outside workspace is denied: ${rawPath}`)
        }
        if (rel === ".harness" || rel.startsWith(".harness/")) {
          throw new Error(`Access to .harness is denied: ${rel}`)
        }
        if (EDIT_TOOLS.has(tool)) {
          for (const rule of PROTECTED_PATTERNS) {
            if (rule.regex.test(rel)) {
              throw new Error(`Protected file cannot be modified (${rule.glob}): ${rel}`)
            }
          }
        }
      }
    })
  },
}
