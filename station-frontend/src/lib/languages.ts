/**
 * Language metadata for the station screen (PRD §4.1, §5.2, Appendix A).
 *
 * Keys here are the backend's problem-language keys (`c`, `cpp`, `python`,
 * `java`, `javascript`) — they must match `problem.languages` exactly and
 * the backend's LANGUAGE_META mapping to Piston (main.c / main.cpp /
 * main.py / Main.java / main.js). Java: `public class Main` in
 * `Main.java` is frozen (Phase 1 verified).
 */

export interface LanguageMeta {
  key: string;
  label: string;
  monacoId: string;
  extension: string;
  /** Snippet shown in the "Reading input" help panel. */
  inputHintTitle: string;
  inputHintCode: string;
  /** Used only if the problem provides no starter code for the language. */
  fallbackStarter: string;
}

export const LANGUAGES: Record<string, LanguageMeta> = {
  c: {
    key: "c",
    label: "C",
    monacoId: "c",
    extension: "c",
    inputHintTitle: "Reading input (C)",
    inputHintCode: `int n;
if (scanf("%d", &n) == 1) {
    /* n holds the first integer */
}`,
    fallbackStarter:
      '#include <stdio.h>\n\nint main(void) {\n    /* TODO: read from stdin, write to stdout */\n    return 0;\n}\n',
  },
  cpp: {
    key: "cpp",
    label: "C++",
    monacoId: "cpp",
    extension: "cpp",
    inputHintTitle: "Reading input (C++)",
    inputHintCode: `ios::sync_with_stdio(false);
cin.tie(nullptr);

int n;
if (cin >> n) {
    /* n holds the first integer */
}`,
    fallbackStarter:
      "#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    ios::sync_with_stdio(false);\n    cin.tie(nullptr);\n    /* TODO: read from stdin, write to stdout */\n    return 0;\n}\n",
  },
  python: {
    key: "python",
    label: "Python",
    monacoId: "python",
    extension: "py",
    inputHintTitle: "Reading input (Python)",
    inputHintCode: `import sys

data = sys.stdin.read().split()
# data: list of whitespace-separated tokens from stdin`,
    fallbackStarter:
      "import sys\n\n\ndef solve() -> None:\n    data = sys.stdin.read().split()\n    # TODO: compute the answer and print it\n\n\nif __name__ == \"__main__\":\n    solve()\n",
  },
  java: {
    key: "java",
    label: "Java",
    monacoId: "java",
    extension: "java",
    inputHintTitle: "Reading input (Java)",
    inputHintCode: `import java.util.Scanner;

Scanner sc = new Scanner(System.in);
while (sc.hasNext()) {
    String token = sc.next();
    /* process token */
}`,
    fallbackStarter:
      "import java.util.Scanner;\n\npublic class Main {\n    public static void main(String[] args) {\n        Scanner sc = new Scanner(System.in);\n        // TODO: read from stdin, write to stdout\n    }\n}\n",
  },
  javascript: {
    key: "javascript",
    label: "JavaScript",
    monacoId: "javascript",
    extension: "js",
    inputHintTitle: "Reading input (JavaScript / Node)",
    inputHintCode: `const fs = require("fs");
const data = fs.readFileSync(0, "utf8").trim().split(/\\s+/);
// data: tokens read from stdin`,
    fallbackStarter:
      'const fs = require("fs");\n\nconst data = fs.readFileSync(0, "utf8").trim().split(/\\s+/);\n// TODO: compute the answer and print it\n',
  },
};

export function languageMeta(key: string): LanguageMeta {
  return (
    LANGUAGES[key] ?? {
      key,
      label: key,
      monacoId: "plaintext",
      extension: "txt",
      inputHintTitle: `Reading input (${key})`,
      inputHintCode: "",
      fallbackStarter: "",
    }
  );
}
