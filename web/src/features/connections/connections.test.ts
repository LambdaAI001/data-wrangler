import type { Connection } from "../../api/types";
import { connectionPayload, EMPTY_FORM, validateConnection, type ConnectionForm } from "./ConnectionDialog";
import { kindMeta } from "./kinds";

const VALID: ConnectionForm = {
  name: "Warehouse",
  kind: "postgres",
  host: "db.example.com",
  port: "",
  database: "claims",
  username: "reader",
  password: "secret",
};

const SAVED: Connection = {
  id: "c1",
  name: "Warehouse",
  kind: "postgres",
  host: "db.example.com",
  port: 5432,
  database: "claims",
  username: "reader",
  options: {},
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

describe("validateConnection", () => {
  it("passes a complete form", () => {
    expect(validateConnection(VALID, false)).toEqual({});
  });

  it("flags every missing field on create", () => {
    expect(Object.keys(validateConnection(EMPTY_FORM, false)).sort()).toEqual(
      ["database", "host", "name", "password", "username"].sort(),
    );
  });

  it("checks the port range and host spaces", () => {
    expect(validateConnection({ ...VALID, port: "0" }, false).port).toBeDefined();
    expect(validateConnection({ ...VALID, port: "70000" }, false).port).toBeDefined();
    expect(validateConnection({ ...VALID, port: "5433" }, false).port).toBeUndefined();
    expect(validateConnection({ ...VALID, host: "db host" }, false).host).toBeDefined();
  });

  it("lets an edit keep the stored password", () => {
    expect(validateConnection({ ...VALID, password: "" }, true)).toEqual({});
  });
});

describe("connectionPayload", () => {
  it("sends every field on create, with a null port for the default", () => {
    expect(connectionPayload(VALID, null)).toEqual({
      name: "Warehouse",
      kind: "postgres",
      host: "db.example.com",
      port: null,
      database: "claims",
      username: "reader",
      password: "secret",
    });
  });

  it("sends only changed fields on edit, and no password when blank", () => {
    const form: ConnectionForm = { ...VALID, port: "5432", host: " db2.example.com ", password: "" };
    expect(connectionPayload(form, SAVED)).toEqual({ host: "db2.example.com" });
    expect(connectionPayload({ ...form, password: "new", port: "6543" }, SAVED)).toEqual({
      host: "db2.example.com",
      port: 6543,
      password: "new",
    });
  });
});

describe("kindMeta", () => {
  it("knows the default ports", () => {
    expect(kindMeta("postgres").defaultPort).toBe(5432);
    expect(kindMeta("mysql").defaultPort).toBe(3306);
    expect(kindMeta("sqlserver").defaultPort).toBe(1433);
  });
});
