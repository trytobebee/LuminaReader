#!/bin/sh
case " $RENEWED_DOMAINS " in
  *" reader.owenw.me "*) /usr/sbin/nginx -t && /bin/systemctl reload nginx ;;
esac
