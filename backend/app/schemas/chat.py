from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000, pattern=r"\S")


class AnswerSection(BaseModel):
    text: str
    source_ids: list[str]


class CitationResponse(BaseModel):
    id: str
    file_path: str
    start_line: int
    end_line: int
    symbol: str | None
    url: str


class ChatResponse(BaseModel):
    # False means the code did not contain enough to answer.
    sufficient: bool
    sections: list[AnswerSection]
    citations: list[CitationResponse]