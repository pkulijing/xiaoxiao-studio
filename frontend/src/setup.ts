import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";
import { TestUploadXHR } from "./testUploadXHR";

beforeEach(() => vi.stubGlobal("XMLHttpRequest", TestUploadXHR));

afterEach(cleanup);
