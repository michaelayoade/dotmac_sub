"""Survey list filters the owner query before counting and paging."""

from app.models.comms import Survey
from app.services import surveys as survey_service


def test_surveys_list_pages_beyond_the_old_200_row_cap(db_session):
    db_session.add_all(Survey(name=f"Survey {index:03d}") for index in range(201))
    db_session.add(Survey(name="Literal%Survey"))
    db_session.flush()

    last = survey_service.read_surveys_page(
        db_session,
        list_query=survey_service.SURVEYS_LIST.build_query(
            search="Survey ",
            filters={"status": "draft"},
            sort_by="name",
            sort_dir="asc",
            page=9,
        ),
    )
    assert last.page_meta.total_items == 201
    assert last.page_meta.total_pages == 9
    assert [survey.name for survey in last.surveys] == ["Survey 200"]

    literal = survey_service.read_surveys_page(
        db_session,
        list_query=survey_service.SURVEYS_LIST.build_query(search="%", filters={}),
    )
    assert literal.page_meta.total_items == 1
    assert [survey.name for survey in literal.surveys] == ["Literal%Survey"]
