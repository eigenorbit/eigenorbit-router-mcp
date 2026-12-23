# Repository Coverage

[Full report](https://htmlpreview.github.io/?https://github.com/eigenorbit/eigenorbit-router-mcp/blob/python-coverage-comment-action-data/htmlcov/index.html)

| Name                                        |    Stmts |     Miss |   Branch |   BrPart |   Cover |   Missing |
|-------------------------------------------- | -------: | -------: | -------: | -------: | ------: | --------: |
| src/eigenorbit\_router\_mcp/\_\_init\_\_.py |        2 |        0 |        0 |        0 |    100% |           |
| src/eigenorbit\_router\_mcp/\_text.py       |       13 |        0 |        0 |        0 |    100% |           |
| src/eigenorbit\_router\_mcp/circuits.py     |       36 |        0 |        6 |        0 |    100% |           |
| src/eigenorbit\_router\_mcp/devices.py      |       58 |        3 |       10 |        1 |     94% |23, 121-122 |
| src/eigenorbit\_router\_mcp/jobs.py         |      276 |        8 |       86 |        8 |     96% |179, 188, 243, 296, 397, 410, 427-\>429, 436, 511 |
| src/eigenorbit\_router\_mcp/runs.py         |       76 |        0 |        4 |        0 |    100% |           |
| src/eigenorbit\_router\_mcp/server.py       |       53 |        2 |        2 |        1 |     95% |  175, 179 |
| src/eigenorbit\_router\_mcp/settings.py     |       34 |        0 |        2 |        0 |    100% |           |
| **TOTAL**                                   |  **548** |   **13** |  **110** |   **10** | **97%** |           |


## Setup coverage badge

Below are examples of the badges you can use in your main branch `README` file.

### Direct image

[![Coverage badge](https://raw.githubusercontent.com/eigenorbit/eigenorbit-router-mcp/python-coverage-comment-action-data/badge.svg)](https://htmlpreview.github.io/?https://github.com/eigenorbit/eigenorbit-router-mcp/blob/python-coverage-comment-action-data/htmlcov/index.html)

This is the one to use if your repository is private or if you don't want to customize anything.

### [Shields.io](https://shields.io) Json Endpoint

[![Coverage badge](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/eigenorbit/eigenorbit-router-mcp/python-coverage-comment-action-data/endpoint.json)](https://htmlpreview.github.io/?https://github.com/eigenorbit/eigenorbit-router-mcp/blob/python-coverage-comment-action-data/htmlcov/index.html)

Using this one will allow you to [customize](https://shields.io/endpoint) the look of your badge.
It won't work with private repositories. It won't be refreshed more than once per five minutes.

### [Shields.io](https://shields.io) Dynamic Badge

[![Coverage badge](https://img.shields.io/badge/dynamic/json?color=brightgreen&label=coverage&query=%24.message&url=https%3A%2F%2Fraw.githubusercontent.com%2Feigenorbit%2Feigenorbit-router-mcp%2Fpython-coverage-comment-action-data%2Fendpoint.json)](https://htmlpreview.github.io/?https://github.com/eigenorbit/eigenorbit-router-mcp/blob/python-coverage-comment-action-data/htmlcov/index.html)

This one will always be the same color. It won't work for private repos. I'm not even sure why we included it.

## What is that?

This branch is part of the
[python-coverage-comment-action](https://github.com/marketplace/actions/python-coverage-comment)
GitHub Action. All the files in this branch are automatically generated and may be
overwritten at any moment.