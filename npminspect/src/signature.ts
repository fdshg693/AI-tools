/** One line of source text for a declaration: no comments, no bodies, and no inferred types. */

import ts from 'typescript';
import { oneLine } from './config';

/** Longer ones, such as a table in JavaScript, are cut while they are read. */
const TEXT_LIMIT = 10_000;
const LEFT_OUT = new Set([
  ts.SyntaxKind.ExportKeyword,
  ts.SyntaxKind.DeclareKeyword,
  ts.SyntaxKind.DefaultKeyword,
]);

function bodyOf(node: ts.Node): ts.Node | undefined {
  return ts.isFunctionLike(node) && 'body' in node ? (node.body as ts.Node | undefined) : undefined;
}

/** The `: Type` and `<T>` parts of `children`. */
function typeParts(node: ts.Node, children: readonly ts.Node[]): Set<ts.Node> {
  const parts = new Set<ts.Node>();
  if (!ts.isFunctionLike(node) && !ts.isParameter(node)) return parts;
  const open = children.findIndex((child) => child.kind === ts.SyntaxKind.LessThanToken);
  const close = children.findIndex((child) => child.kind === ts.SyntaxKind.GreaterThanToken);
  if (open !== -1) children.slice(open, close + 1).forEach((child) => parts.add(child));
  const type = node.type ? children.indexOf(node.type) : -1;
  if (type !== -1) parts.add(children[type - 1]!).add(children[type]!);
  return parts;
}

function sourceText(root: ts.Node, types: boolean): string {
  const file = root.getSourceFile();
  let text = '';
  let end = -1;
  const visit = (node: ts.Node): void => {
    if (text.length > TEXT_LIMIT) return;
    if (ts.isJSDoc(node)) return;
    let children = node.getChildren(file);
    if (!children.length) {
      const start = node.getStart(file);
      if (start === node.end) return;
      const token = file.text.slice(start, node.end);
      if (text && start > end) {
        // A list over several lines reads better as `(a, b)` than as `( a, b, )`.
        const isBroken = file.text.slice(end, start).includes('\n');
        if (isBroken && /^[)\]>]$/.test(token)) text = text.replace(/,$/, '');
        else if (!isBroken || !/[([<]$/.test(text)) text += ' ';
      }
      text += token;
      end = node.end;
      return;
    }
    if (ts.isClassLike(node) || ts.isInterfaceDeclaration(node)) {
      const brace = children.findIndex((child) => child.kind === ts.SyntaxKind.OpenBraceToken);
      if (brace !== -1) children = children.slice(0, brace);
    }
    const body = bodyOf(node);
    const skipped = types ? undefined : typeParts(node, children);
    for (const child of children) {
      if (child === body || skipped?.has(child)) {
        if (child === body && ts.isArrowFunction(node)) text += ' …';
        end = child.end;
      } else if (node === root && child.kind === ts.SyntaxKind.SyntaxList && isModifiers(child)) {
        child
          .getChildren(file)
          .filter((part) => !LEFT_OUT.has(part.kind))
          .forEach(visit);
      } else visit(child);
    }
  };
  visit(root);
  return oneLine(text).replace(/;$/, '');
}

function isModifiers(list: ts.Node): boolean {
  const [first] = list.getChildren();
  return first !== undefined && ts.isModifier(first);
}

function textOf(node: ts.Node, types: boolean): string {
  if (ts.isSourceFile(node)) return '';
  if (ts.isModuleDeclaration(node)) {
    return `${ts.isStringLiteral(node.name) ? 'module' : 'namespace'} ${node.name.getText()}`;
  }
  const list = ts.findAncestor(node, ts.isVariableDeclarationList);
  if (list && ts.isBindingElement(node)) return `${keyword(list)} ${node.name.getText()}`;
  const text = sourceText(node, types);
  return list && ts.isVariableDeclaration(node) ? `${keyword(list)} ${text}` : text;
}

function keyword(list: ts.VariableDeclarationList): string {
  const flags = list.flags & ts.NodeFlags.BlockScoped;
  if (flags === ts.NodeFlags.Const) return 'const';
  return flags === ts.NodeFlags.Let ? 'let' : 'var';
}

export function signatureOf(node: ts.Node): string {
  return textOf(node, true);
}

/** The signature of a function without its types; undefined for anything else. */
export function shortSignature(node: ts.Node): string | undefined {
  return ts.isFunctionLike(node) ? textOf(node, false) : undefined;
}
