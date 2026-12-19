"""``fullcast ui``: a local web page to follow a production, act on it and answer the AI.

``routing`` holds the route table the tabs register on, ``server`` the HTTP server and its
security checks, ``files`` the servable files, ``views`` the read models and the spoiler
filter every volume's data goes through, ``command`` the ``fullcast ui`` command. The page
itself is plain HTML, CSS and ES modules under ``static/``.
"""
