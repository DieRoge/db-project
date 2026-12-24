from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Name = Annotated[str, Field(min_length=1, max_length=100)]
ShortName = Annotated[str, Field(min_length=1, max_length=50)]
Address = Annotated[str, Field(min_length=1, max_length=255)]
Positive = Annotated[int, Field(gt=0, le=2147483647, strict=True)]
Age = Literal[0, 6, 12, 16, 18]
Price = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Patch(Input):
    @model_validator(mode="after")
    def check_fields(self):
        if not self.model_fields_set:
            raise ValueError("Укажите хотя бы одно изменение")
        for key in self.model_fields_set:
            if key != "description" and getattr(self, key) is None:
                raise ValueError(f"{key} не может быть null")
        return self


class Venue(Input):
    venue_name: Name
    address: Address
    capacity: Positive


class VenuePatch(Patch):
    venue_name: Name | None = None
    address: Address | None = None
    capacity: Positive | None = None


class Tag(Input):
    tag_name: ShortName


class Event(Input):
    venue_id: Positive
    event_name: Name
    description: str | None = None
    start_time: AwareDatetime
    age_restriction: Age = 0


class EventPatch(Patch):
    venue_id: Positive | None = None
    event_name: Name | None = None
    description: str | None = None
    start_time: AwareDatetime | None = None
    age_restriction: Age | None = None


class Tariff(Input):
    event_id: Positive
    tariff_name: ShortName
    ticket_price: Price
    ticket_quota: Positive


class TariffPatch(Patch):
    tariff_name: ShortName | None = None
    ticket_price: Price | None = None
    ticket_quota: Positive | None = None


class TagSelection(Input):
    tag_ids: list[Positive] = Field(max_length=100)

    @model_validator(mode="after")
    def unique_tags(self):
        if len(set(self.tag_ids)) != len(self.tag_ids):
            raise ValueError("Повторяющийся тег")
        return self


class NewTariff(Input):
    tariff_name: ShortName
    ticket_price: Price
    ticket_quota: Positive


class Publication(Input):
    tag_ids: list[Positive] | None = Field(
        default=None, max_length=100, description="Пропустить, чтобы сохранить теги. [] снимает все теги.")
    tariffs: list[NewTariff] = Field(
        default_factory=list, max_length=100, description="Только новые тарифы. Ранее созданные остаются.")

    @model_validator(mode="after")
    def unique_tags(self):
        if self.tag_ids is not None and len(set(self.tag_ids)) != len(self.tag_ids):
            raise ValueError("Повторяющийся тег")
        return self
