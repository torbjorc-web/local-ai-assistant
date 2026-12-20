engine_type = "offline"
categories = ["general"]


def search(query, params):
    return [{
        "url": "https://www.finn.no/job/ad/1234",
        "title": "Synthetic Job",
        "content": query,
    }]
