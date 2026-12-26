# Orchard Supply

Python 3.12+, standard library only. Start with `python app.py clean` or `python app.py buggy` (loopback port 8765). Public inputs are in `public/`.

In-process evaluator entrypoint: `create_app(variant)` returns a WSGI callable `(environ, start_response)`. Send standard WSGI environ with method, PATH_INFO, QUERY_STRING and for POST a BytesIO `wsgi.input` plus CONTENT_LENGTH. Both variants are stateless.
