import type { Option } from "./contracts";

const tripNames: Record<string, string> = {
  "yana-main": "Основной рейс",
  "yana-shallow": "Ускоренный рейс",
  "yana-reserve": "Малый резерв",
};

export const tripLabel = (option: Option) => tripNames[option.id] ?? option.label;
