-- Expand phase only: old and new code both keep working.
SET lock_timeout = '2s';
SET statement_timeout = '30s';
ALTER TABLE users ADD COLUMN email_new varchar(255);
CREATE INDEX CONCURRENTLY idx_users_email_new ON users(email_new);
ALTER TABLE orders ADD CONSTRAINT fk_user FOREIGN KEY (user_id) REFERENCES users(id) NOT VALID;
