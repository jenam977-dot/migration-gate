-- One release that does everything at once: the classic outage.
ALTER TABLE users ADD COLUMN email_new varchar(255) NOT NULL;
ALTER TABLE users RENAME COLUMN name TO full_name;
ALTER TABLE users DROP COLUMN legacy_token;
CREATE UNIQUE INDEX idx_users_email ON users(email_new);
ALTER TABLE orders ADD CONSTRAINT fk_user FOREIGN KEY (user_id) REFERENCES users(id);
UPDATE users SET email_new = email;
DELETE FROM sessions;
DROP TABLE old_users_backup;
ALTER TABLE accounts DISABLE ROW LEVEL SECURITY;
